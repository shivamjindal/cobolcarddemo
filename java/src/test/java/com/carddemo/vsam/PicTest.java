package com.carddemo.vsam;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.math.BigDecimal;
import org.junit.jupiter.api.Test;

class PicTest {

    private static byte[] bytes(int... values) {
        byte[] result = new byte[values.length];
        for (int i = 0; i < values.length; i++) result[i] = (byte) values[i];
        return result;
    }

    private static void assertCodec(Pic pic, byte[] encoded, Object decoded) {
        assertThat(pic.length()).isEqualTo(encoded.length);
        assertThat(pic.decode(encoded, 0)).isEqualTo(decoded);
        byte[] actual = new byte[encoded.length];
        pic.encode(decoded, actual, 0);
        assertThat(actual).isEqualTo(encoded);
    }

    @Test
    void zonedDecimalCarriesTheSignInTheLastZoneNibble() {
        Pic amount = new Pic.Numeric(7, 2, true, Pic.Usage.DISPLAY);
        assertCodec(amount, bytes(0xF0, 0xF0, 0xF1, 0xF2, 0xF3, 0xF4, 0xC5), new BigDecimal("123.45"));
        assertCodec(amount, bytes(0xF0, 0xF0, 0xF1, 0xF2, 0xF3, 0xF4, 0xD5), new BigDecimal("-123.45"));
    }

    @Test
    void unsignedZonedDecimalRejectsASignNibble() {
        Pic id = new Pic.Numeric(2, 0, false, Pic.Usage.DISPLAY);
        assertCodec(id, bytes(0xF4, 0xF2), new BigDecimal("42"));
        assertThatThrownBy(() -> id.decode(bytes(0xF4, 0xC2), 0)).isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> id.encode(new BigDecimal("-1"), new byte[2], 0)).isInstanceOf(IllegalArgumentException.class);
    }

    @Test
    void packedDecimalStoresTwoDigitsPerByteAndASignNibble() {
        assertCodec(new Pic.Numeric(5, 2, true, Pic.Usage.PACKED), bytes(0x12, 0x34, 0x5D), new BigDecimal("-123.45"));
        assertCodec(new Pic.Numeric(4, 0, false, Pic.Usage.PACKED), bytes(0x00, 0x99, 0x9F), new BigDecimal("999"));
    }

    @Test
    void binaryIsBigEndianSizedByDigitCount() {
        assertCodec(new Pic.Numeric(5, 0, false, Pic.Usage.BINARY), bytes(0x00, 0x01, 0x11, 0x70), new BigDecimal("70000"));
        assertCodec(new Pic.Numeric(4, 2, true, Pic.Usage.BINARY), bytes(0xFF, 0x85), new BigDecimal("-1.23"));
    }

    @Test
    void alphanumericIsEbcdicPaddedWithSpaces() {
        assertCodec(new Pic.Alphanumeric(5), bytes(0xC1, 0xC2, 0x40, 0x40, 0x40), "AB   ");
        assertThatThrownBy(() -> new Pic.Alphanumeric(1).encode("AB", new byte[1], 0)).isInstanceOf(IllegalArgumentException.class);
    }

    @Test
    void numericEncodeRejectsValuesWiderThanThePicture() {
        assertThatThrownBy(() -> new Pic.Numeric(3, 0, false, Pic.Usage.DISPLAY).encode(new BigDecimal("1000"), new byte[3], 0))
                .isInstanceOf(IllegalArgumentException.class);
    }
}
