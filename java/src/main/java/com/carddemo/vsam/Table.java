package com.carddemo.vsam;

import java.nio.file.Path;
import java.util.List;
import java.util.Optional;

/** A Postgres table resolved from a KSDS cluster, its copybook, and the registry in {@link VsamTables}. */
public record Table(
        String name,
        Listcat.Ksds source,
        String copybook,
        List<Column> columns,
        List<Column> primaryKey,
        List<Index> indexes,
        List<ForeignKey> foreignKeys,
        Optional<Path> seedFile) {

    public record Index(Listcat.AlternateIndex source, List<Column> columns) {}

    public record ForeignKey(List<Column> columns, Table references) {}

    public int recordLength() {
        return source.recordLength();
    }

    public Column column(String name) {
        return columns.stream()
                .filter(c -> c.name().equals(name))
                .findFirst()
                .orElseThrow(() -> new IllegalArgumentException(this.name + " has no column " + name));
    }
}
