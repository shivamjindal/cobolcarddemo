package com.carddemo.vsam;

import static java.util.stream.Collectors.joining;

import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;
import org.springframework.transaction.annotation.Transactional;

/** Loads fixed-length EBCDIC VSAM unload files into the tables from {@link VsamTables}. */
@Component
public class SampleDataLoader {

    private final JdbcTemplate jdbc;

    public SampleDataLoader(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    /** Replaces the rows of every table with its seed file, so reruns converge to the same state. */
    @Transactional
    public Map<String, Integer> loadAll(List<Table> tables) {
        jdbc.execute("truncate table " + tables.stream().map(Table::name).collect(joining(", ")));
        Map<String, Integer> counts = new LinkedHashMap<>();
        for (Table table : tables) {
            counts.put(table.name(), table.seedFile().map(file -> load(table, file)).orElse(0));
        }
        return counts;
    }

    /** Inserts every record of {@code file}, decoded with the table's copybook layout. */
    @Transactional
    public int load(Table table, Path file) {
        byte[] data = read(file);
        int length = table.recordLength();
        if (data.length % length != 0) {
            throw new IllegalArgumentException(file + " is " + data.length + " bytes, not a multiple of " + length);
        }
        List<Object[]> rows = new ArrayList<>();
        for (int start = 0; start < data.length; start += length) {
            byte[] record = Arrays.copyOfRange(data, start, start + length);
            Object[] row = new Object[table.columns().size()];
            for (int i = 0; i < row.length; i++) {
                Column column = table.columns().get(i);
                try {
                    row[i] = column.decode(record);
                } catch (RuntimeException e) {
                    throw new IllegalArgumentException(file.getFileName() + " record " + (start / length + 1)
                            + " field " + column.field().name() + ": " + e.getMessage(), e);
                }
            }
            rows.add(row);
        }
        String columns = table.columns().stream().map(Column::name).collect(joining(", "));
        String parameters = String.join(", ", Collections.nCopies(table.columns().size(), "?"));
        jdbc.batchUpdate("insert into " + table.name() + " (" + columns + ") values (" + parameters + ")", rows);
        return rows.size();
    }

    private static byte[] read(Path file) {
        try {
            return Files.readAllBytes(file);
        } catch (IOException e) {
            throw new UncheckedIOException(e);
        }
    }
}
