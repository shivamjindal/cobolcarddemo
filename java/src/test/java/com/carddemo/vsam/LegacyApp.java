package com.carddemo.vsam;

import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.file.Path;
import java.util.List;

/** The legacy CardDemo sources at the repository root, next to this Maven project. */
final class LegacyApp {

    static final Path DIR = Path.of("..", "app");

    static final List<Table> TABLES = load();

    static Table table(String name) {
        return TABLES.stream().filter(t -> t.name().equals(name)).findFirst().orElseThrow();
    }

    private static List<Table> load() {
        try {
            return VsamTables.load(DIR);
        } catch (IOException e) {
            throw new UncheckedIOException(e);
        }
    }

    private LegacyApp() {}
}
