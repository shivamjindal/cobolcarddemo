package com.carddemo.vsam;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import org.junit.jupiter.api.Test;

class CopybookTest {

    @Test
    void parsesOffsetsAndPicturesAndSkipsFillerGroupsAndConditions() {
        String source = """
                      *    Sample record (RECLN 30)
                000100 01  SAMPLE-RECORD.                                               00010000
                           05  SAMPLE-KEY.
                              10 SAMPLE-ID                  PIC 9(04).
                              10 SAMPLE-TYPE                PIC X(02).
                           05  SAMPLE-AMT                   PIC S9(05)V99.
                               88 SAMPLE-ZERO               VALUE 0.
                           05  SAMPLE-PACKED                PIC S9(03)V99 COMP-3.
                           05  SAMPLE-COUNT                 PIC 9(05) USAGE IS COMP.
                           05  FILLER                       PIC X(10).
                """;

        Copybook copybook = Copybook.parse("SAMPLE", source);

        assertThat(copybook.length()).isEqualTo(30);
        assertThat(copybook.fields()).containsExactly(
                new Field("SAMPLE-ID", 0, new Pic.Numeric(4, 0, false, Pic.Usage.DISPLAY), "9(04)"),
                new Field("SAMPLE-TYPE", 4, new Pic.Alphanumeric(2), "X(02)"),
                new Field("SAMPLE-AMT", 6, new Pic.Numeric(7, 2, true, Pic.Usage.DISPLAY), "S9(05)V99"),
                new Field("SAMPLE-PACKED", 13, new Pic.Numeric(5, 2, true, Pic.Usage.PACKED), "S9(03)V99 COMP-3"),
                new Field("SAMPLE-COUNT", 16, new Pic.Numeric(5, 0, false, Pic.Usage.BINARY), "9(05) COMP"));
    }

    @Test
    void rejectsLayoutsItCannotFlattenIntoColumns() {
        assertThatThrownBy(() -> Copybook.parse("X", """
                       01  REC.
                           05  LINES OCCURS 3 TIMES PIC X(10).
                """)).isInstanceOf(UnsupportedOperationException.class);
        assertThatThrownBy(() -> Copybook.parse("X", """
                       01  REC.
                           05  AMT  PIC -ZZZ,ZZ9.99.
                """)).isInstanceOf(UnsupportedOperationException.class);
    }
}
