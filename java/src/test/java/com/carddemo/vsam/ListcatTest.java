package com.carddemo.vsam;

import static org.assertj.core.api.Assertions.assertThat;

import com.carddemo.vsam.Listcat.AlternateIndex;
import com.carddemo.vsam.Listcat.Ksds;
import java.io.IOException;
import java.nio.file.Files;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;

class ListcatTest {

    @Test
    void readsKeysRecordLengthsAndAlternateIndexesFromTheCardDemoCatalog() throws IOException {
        Map<String, Ksds> catalog = Listcat.parse(Files.readString(LegacyApp.DIR.resolve("catlg/LISTCAT.txt")));

        assertThat(catalog).hasSize(10);
        assertThat(catalog.get("AWS.M2.CARDDEMO.CARDDATA.VSAM.KSDS")).isEqualTo(new Ksds(
                "AWS.M2.CARDDEMO.CARDDATA.VSAM.KSDS", 0, 16, 150,
                List.of(new AlternateIndex("AWS.M2.CARDDEMO.CARDDATA.VSAM.AIX", 16, 11, false))));
        assertThat(catalog.get("AWS.M2.CARDDEMO.TRANSACT.VSAM.KSDS").alternateIndexes())
                .containsExactly(new AlternateIndex("AWS.M2.CARDDEMO.TRANSACT.VSAM.AIX", 304, 26, false));
        assertThat(catalog.get("AWS.M2.CARDDEMO.TCATBALF.VSAM.KSDS"))
                .isEqualTo(new Ksds("AWS.M2.CARDDEMO.TCATBALF.VSAM.KSDS", 0, 17, 50, List.of()));
        assertThat(catalog.get("AWS.M2.CARDDEMO.USRSEC.VSAM.KSDS"))
                .isEqualTo(new Ksds("AWS.M2.CARDDEMO.USRSEC.VSAM.KSDS", 0, 8, 80, List.of()));
    }
}
