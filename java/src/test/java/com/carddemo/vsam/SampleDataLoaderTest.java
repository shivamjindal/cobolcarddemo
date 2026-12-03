package com.carddemo.vsam;

import static java.util.Map.entry;
import static java.util.stream.Collectors.joining;
import static org.assertj.core.api.Assertions.assertThat;

import java.io.IOException;
import java.io.UncheckedIOException;
import java.math.BigDecimal;
import java.nio.file.Files;
import java.nio.file.Path;
import java.sql.Date;
import java.sql.Timestamp;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HexFormat;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.testcontainers.service.connection.ServiceConnection;
import org.springframework.jdbc.core.JdbcTemplate;
import org.testcontainers.junit.jupiter.Container;
import org.testcontainers.junit.jupiter.Testcontainers;
import org.testcontainers.postgresql.PostgreSQLContainer;

@SpringBootTest
@Testcontainers
class SampleDataLoaderTest {

    @Container
    @ServiceConnection
    static PostgreSQLContainer postgres = new PostgreSQLContainer("postgres:17-alpine");

    private static final Path DAILY_TRANSACTIONS = LegacyApp.DIR.resolve("data/EBCDIC/AWS.M2.CARDDEMO.DALYTRAN.PS");

    @Autowired
    SampleDataLoader loader;

    @Autowired
    JdbcTemplate jdbc;

    private Map<String, Integer> loaded;

    @BeforeEach
    void loadSampleData() {
        loaded = loader.loadAll(LegacyApp.TABLES);
    }

    @Test
    void flywayAppliesTheGeneratedMigration() {
        assertThat(jdbc.queryForList("select version, success from flyway_schema_history"))
                .containsExactly(Map.of("version", "1", "success", true));
    }

    @Test
    void loadsEveryRecordOfEverySeedFile() {
        Map<String, Integer> expected = Map.ofEntries(
                entry("transaction_types", 7),
                entry("transaction_categories", 18),
                entry("disclosure_groups", 51),
                entry("customers", 50),
                entry("accounts", 50),
                entry("cards", 50),
                entry("card_xref", 50),
                entry("transaction_category_balances", 50),
                entry("transactions", 0),
                entry("users", 10));

        assertThat(loaded).isEqualTo(expected);
        expected.forEach((table, count) ->
                assertThat(jdbc.queryForObject("select count(*) from " + table, Integer.class)).as(table).isEqualTo(count));
    }

    @Test
    void reloadingConvergesToTheSameRows() {
        String before = snapshot();

        assertThat(loader.loadAll(LegacyApp.TABLES)).isEqualTo(loaded);
        assertThat(snapshot()).isEqualTo(before);
    }

    @Test
    void decodesZonedDecimalsDatesAndTrimmedText() {
        assertThat(jdbc.queryForMap("select * from accounts where acct_id = 1")).containsAllEntriesOf(Map.ofEntries(
                entry("acct_active_status", "Y"),
                entry("acct_curr_bal", new BigDecimal("194.00")),
                entry("acct_credit_limit", new BigDecimal("2020.00")),
                entry("acct_cash_credit_limit", new BigDecimal("1020.00")),
                entry("acct_open_date", Date.valueOf("2014-11-20")),
                entry("acct_expiration_date", Date.valueOf("2025-05-20")),
                entry("acct_reissue_date", Date.valueOf("2025-05-20")),
                entry("acct_curr_cyc_debit", new BigDecimal("0.00")),
                entry("acct_addr_zip", "A000000000"),
                entry("acct_group_id", "")));
        assertThat(jdbc.queryForMap("select * from customers where cust_id = 1")).containsAllEntriesOf(Map.ofEntries(
                entry("cust_first_name", "Immanuel"),
                entry("cust_last_name", "Kessler"),
                entry("cust_addr_line_2", "Apt. 802"),
                entry("cust_phone_num_1", "(908)119-8310"),
                entry("cust_ssn", 20973888),
                entry("cust_govt_issued_id", "00000000000049368437"),
                entry("cust_dob", Date.valueOf("1961-06-08")),
                entry("cust_fico_credit_score", 274)));
        assertThat(jdbc.queryForMap("select * from cards where card_num = '0500024453765740'")).containsAllEntriesOf(Map.of(
                "card_acct_id", 50L,
                "card_cvv_cd", 747,
                "card_embossed_name", "Aniya Von",
                "card_expiration_date", Date.valueOf("2023-03-09")));
        assertThat(jdbc.queryForMap("select * from card_xref where xref_card_num = '0500024453765740'"))
                .containsAllEntriesOf(Map.of("xref_cust_id", 50, "xref_acct_id", 50L));
        assertThat(jdbc.queryForMap("select * from disclosure_groups where dis_acct_group_id = 'A000000000' and dis_tran_type_cd = '01' and dis_tran_cat_cd = 1"))
                .containsEntry("dis_int_rate", new BigDecimal("15.00"));
        assertThat(jdbc.queryForMap("select * from users where sec_usr_id = 'ADMIN001'")).containsAllEntriesOf(Map.of(
                "sec_usr_fname", "MARGARET", "sec_usr_lname", "GOLD", "sec_usr_type", "A"));
    }

    @Test
    void transactionsTableAcceptsTheDailyTransactionRecordLayout() {
        Table transactions = LegacyApp.table("transactions");

        assertThat(loader.load(transactions, DAILY_TRANSACTIONS)).isEqualTo(300);
        assertThat(jdbc.queryForMap("select * from transactions where tran_id = '0000000000683580'")).containsAllEntriesOf(Map.of(
                "tran_type_cd", "01",
                "tran_cat_cd", 1,
                "tran_source", "POS TERM",
                "tran_desc", "Purchase at Abshire-Lowe",
                "tran_amt", new BigDecimal("504.77"),
                "tran_merchant_id", 800000000,
                "tran_card_num", "4859452612877065",
                "tran_orig_ts", Timestamp.valueOf("2022-06-10 19:27:53")));
        assertThat(jdbc.queryForMap("select tran_amt, tran_proc_ts from transactions where tran_id = '0000000001774260'"))
                .containsEntry("tran_amt", new BigDecimal("-919.00"))
                .containsEntry("tran_proc_ts", null);
        assertRoundTrip(transactions, DAILY_TRANSACTIONS);
    }

    @Test
    void everyLoadedFieldReencodesToItsSourceBytes() {
        for (Table table : LegacyApp.TABLES) {
            table.seedFile().ifPresent(file -> assertRoundTrip(table, file));
        }
    }

    /** Re-encodes each row with the copybook layout and compares it to the source records, ignoring FILLER bytes. */
    private void assertRoundTrip(Table table, Path file) {
        byte[] data = read(file);
        int length = table.recordLength();
        List<String> source = new ArrayList<>();
        for (int start = 0; start < data.length; start += length) {
            source.add(fieldBytes(table, Arrays.copyOfRange(data, start, start + length)));
        }
        List<String> fromDatabase = jdbc.query("select * from " + table.name(), (rs, n) -> {
            byte[] record = new byte[length];
            for (Column column : table.columns()) {
                column.encode(rs.getObject(column.name(), column.type().javaType()), record);
            }
            return fieldBytes(table, record);
        });
        assertThat(fromDatabase).as(table.name()).containsExactlyInAnyOrderElementsOf(source);
    }

    private static String fieldBytes(Table table, byte[] record) {
        return table.columns().stream()
                .map(c -> HexFormat.of().formatHex(record, c.field().offset(), c.field().offset() + c.field().length()))
                .collect(joining(" "));
    }

    private String snapshot() {
        return LegacyApp.TABLES.stream()
                .map(t -> jdbc.queryForList("select * from " + t.name() + " order by 1, 2").toString())
                .collect(joining("\n"));
    }

    private static byte[] read(Path file) {
        try {
            return Files.readAllBytes(file);
        } catch (IOException e) {
            throw new UncheckedIOException(e);
        }
    }
}
