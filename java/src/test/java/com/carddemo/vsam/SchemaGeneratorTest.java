package com.carddemo.vsam;

import static org.assertj.core.api.Assertions.assertThat;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import org.junit.jupiter.api.Test;
import org.springframework.core.io.ClassPathResource;

class SchemaGeneratorTest {

    @Test
    void committedMigrationMatchesTheGeneratorOutput() throws IOException {
        String committed = new ClassPathResource("db/migration/V1__vsam_ksds_tables.sql").getContentAsString(StandardCharsets.UTF_8);

        assertThat(committed)
                .as("V1__vsam_ksds_tables.sql is stale; regenerate it from java/ with ./mvnw compile exec:java")
                .isEqualTo(SchemaGenerator.ddl(LegacyApp.TABLES));
    }
}
