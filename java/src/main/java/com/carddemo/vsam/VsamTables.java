package com.carddemo.vsam;

import static com.carddemo.vsam.SqlType.Semantic.DATE;
import static com.carddemo.vsam.SqlType.Semantic.TIMESTAMP;
import static java.util.stream.Collectors.toSet;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.stream.Stream;

/**
 * Maps each CardDemo KSDS cluster to a Postgres table. Keys and alternate indexes come from
 * {@code app/catlg/LISTCAT.txt}, columns from {@code app/cpy}, and seed records from {@code app/data/EBCDIC}.
 */
public final class VsamTables {

    private static final String HLQ = "AWS.M2.CARDDEMO.";

    private record Spec(
            String table,
            String dataset,
            String copybook,
            boolean seeded,
            Map<String, SqlType.Semantic> semantics,
            Map<String, String> renames,
            List<Reference> references) {}

    private record Reference(String table, List<String> columns) {}

    private static Reference references(String table, String... columns) {
        return new Reference(table, List.of(columns));
    }

    /** Creation and load order: every table follows the tables it references. */
    private static final List<Spec> SPECS = List.of(
            new Spec("transaction_types", "TRANTYPE", "CVTRA03Y", true, Map.of(), Map.of(), List.of()),
            new Spec("transaction_categories", "TRANCATG", "CVTRA04Y", true, Map.of(), Map.of(),
                    List.of(references("transaction_types", "tran_type_cd"))),
            new Spec("disclosure_groups", "DISCGRP", "CVTRA02Y", true, Map.of(), Map.of(),
                    List.of(references("transaction_categories", "dis_tran_type_cd", "dis_tran_cat_cd"))),
            new Spec("customers", "CUSTDATA", "CVCUS01Y", true,
                    Map.of("CUST-DOB-YYYY-MM-DD", DATE),
                    Map.of("CUST-DOB-YYYY-MM-DD", "cust_dob"),
                    List.of()),
            new Spec("accounts", "ACCTDATA", "CVACT01Y", true,
                    Map.of("ACCT-OPEN-DATE", DATE, "ACCT-EXPIRAION-DATE", DATE, "ACCT-REISSUE-DATE", DATE),
                    Map.of("ACCT-EXPIRAION-DATE", "acct_expiration_date"),
                    List.of()),
            new Spec("cards", "CARDDATA", "CVACT02Y", true,
                    Map.of("CARD-EXPIRAION-DATE", DATE),
                    Map.of("CARD-EXPIRAION-DATE", "card_expiration_date"),
                    List.of(references("accounts", "card_acct_id"))),
            new Spec("card_xref", "CARDXREF", "CVACT03Y", true, Map.of(), Map.of(),
                    List.of(references("cards", "xref_card_num"),
                            references("customers", "xref_cust_id"),
                            references("accounts", "xref_acct_id"))),
            new Spec("transaction_category_balances", "TCATBALF", "CVTRA01Y", true, Map.of(), Map.of(),
                    List.of(references("accounts", "trancat_acct_id"),
                            references("transaction_categories", "trancat_type_cd", "trancat_cd"))),
            // TRANFILE.jcl primes TRANSACT with one low-values record so VSAM can open the empty cluster.
            new Spec("transactions", "TRANSACT", "CVTRA05Y", false,
                    Map.of("TRAN-ORIG-TS", TIMESTAMP, "TRAN-PROC-TS", TIMESTAMP),
                    Map.of(),
                    List.of(references("cards", "tran_card_num"),
                            references("transaction_categories", "tran_type_cd", "tran_cat_cd"))),
            new Spec("users", "USRSEC", "CSUSR01Y", true, Map.of(), Map.of(), List.of()));

    private VsamTables() {}

    public static List<Table> load(Path appDir) throws IOException {
        Map<String, Listcat.Ksds> catalog = Listcat.parse(Files.readString(appDir.resolve("catlg/LISTCAT.txt")));
        Map<String, Table> tables = new LinkedHashMap<>();
        for (Spec spec : SPECS) {
            Listcat.Ksds ksds = catalog.get(HLQ + spec.dataset() + ".VSAM.KSDS");
            if (ksds == null) {
                throw new IllegalStateException(spec.table() + ": no KSDS " + spec.dataset() + " in LISTCAT");
            }
            Copybook copybook = Copybook.read(appDir.resolve("cpy/" + spec.copybook() + ".cpy"));
            if (copybook.length() != ksds.recordLength()) {
                throw new IllegalStateException(spec.table() + ": " + spec.copybook() + " is " + copybook.length()
                        + " bytes but " + ksds.cluster() + " records are " + ksds.recordLength());
            }
            Set<String> fieldNames = copybook.fields().stream().map(Field::name).collect(toSet());
            Stream.concat(spec.semantics().keySet().stream(), spec.renames().keySet().stream())
                    .filter(name -> !fieldNames.contains(name))
                    .findFirst()
                    .ifPresent(name -> {
                        throw new IllegalStateException(spec.table() + ": " + spec.copybook() + " has no field " + name);
                    });
            List<Column> columns = copybook.fields().stream()
                    .map(f -> new Column(
                            spec.renames().getOrDefault(f.name(), f.name().toLowerCase().replace('-', '_')),
                            f,
                            SqlType.of(f.pic(), spec.semantics().get(f.name()))))
                    .toList();
            List<Table.Index> indexes = ksds.alternateIndexes().stream()
                    .map(aix -> new Table.Index(aix, keyColumns(spec.table(), columns, aix.keyOffset(), aix.keyLength())))
                    .toList();
            List<Table.ForeignKey> foreignKeys = spec.references().stream()
                    .map(reference -> foreignKey(spec.table(), columns, tables.get(reference.table()), reference))
                    .toList();
            Optional<Path> seedFile = spec.seeded()
                    ? Optional.of(appDir.resolve("data/EBCDIC/" + HLQ + spec.dataset() + ".PS"))
                    : Optional.empty();
            tables.put(spec.table(), new Table(spec.table(), ksds, copybook.name(), columns,
                    keyColumns(spec.table(), columns, ksds.keyOffset(), ksds.keyLength()),
                    indexes, foreignKeys, seedFile));
        }
        return List.copyOf(tables.values());
    }

    /** The run of whole fields that exactly spans a VSAM key. */
    private static List<Column> keyColumns(String table, List<Column> columns, int offset, int length) {
        List<Column> key = columns.stream()
                .filter(c -> c.field().offset() >= offset && c.field().offset() + c.field().length() <= offset + length)
                .toList();
        int covered = key.stream().mapToInt(c -> c.field().length()).sum();
        if (key.isEmpty() || key.getFirst().field().offset() != offset || covered != length) {
            throw new IllegalStateException(table + ": key at offset " + offset + " length " + length
                    + " does not align with copybook fields");
        }
        return key;
    }

    private static Table.ForeignKey foreignKey(String table, List<Column> columns, Table target, Reference reference) {
        if (target == null) {
            throw new IllegalStateException(table + " references " + reference.table() + ", which must come first");
        }
        List<Column> from = reference.columns().stream()
                .map(name -> columns.stream().filter(c -> c.name().equals(name)).findFirst()
                        .orElseThrow(() -> new IllegalStateException(table + " has no column " + name)))
                .toList();
        List<SqlType> fromTypes = from.stream().map(Column::type).toList();
        List<SqlType> toTypes = target.primaryKey().stream().map(Column::type).toList();
        if (!fromTypes.equals(toTypes)) {
            throw new IllegalStateException(table + " " + reference.columns() + " types " + fromTypes
                    + " do not match " + target.name() + " key types " + toTypes);
        }
        return new Table.ForeignKey(from, target);
    }
}
