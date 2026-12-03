package com.carddemo.vsam;

import java.math.BigDecimal;
import java.math.BigInteger;
import java.nio.charset.Charset;
import java.util.Arrays;

/** A COBOL PICTURE plus USAGE, with its byte length and EBCDIC codec. */
public sealed interface Pic {

    Charset EBCDIC = Charset.forName("IBM037");

    int length();

    /** Returns a {@link String} for alphanumeric pictures and a {@link BigDecimal} for numeric ones. */
    Object decode(byte[] record, int offset);

    void encode(Object value, byte[] record, int offset);

    record Alphanumeric(int length) implements Pic {

        private static final byte SPACE = 0x40;

        @Override
        public String decode(byte[] record, int offset) {
            return new String(record, offset, length, EBCDIC);
        }

        @Override
        public void encode(Object value, byte[] record, int offset) {
            byte[] bytes = ((String) value).getBytes(EBCDIC);
            if (bytes.length > length) {
                throw new IllegalArgumentException("'" + value + "' does not fit X(" + length + ")");
            }
            Arrays.fill(record, offset, offset + length, SPACE);
            System.arraycopy(bytes, 0, record, offset, bytes.length);
        }
    }

    enum Usage { DISPLAY, PACKED, BINARY }

    record Numeric(int digits, int scale, boolean signed, Usage usage) implements Pic {

        private static final int POSITIVE = 0xC, NEGATIVE = 0xD, UNSIGNED = 0xF;

        @Override
        public int length() {
            return switch (usage) {
                case DISPLAY -> digits;
                case PACKED -> digits / 2 + 1;
                case BINARY -> digits <= 4 ? 2 : digits <= 9 ? 4 : 8;
            };
        }

        @Override
        public BigDecimal decode(byte[] record, int offset) {
            BigInteger unscaled = switch (usage) {
                case DISPLAY -> decodeZoned(record, offset);
                case PACKED -> decodePacked(record, offset);
                case BINARY -> signed
                        ? new BigInteger(record, offset, length())
                        : new BigInteger(1, record, offset, length());
            };
            return new BigDecimal(unscaled, scale);
        }

        @Override
        public void encode(Object value, byte[] record, int offset) {
            BigInteger unscaled = ((BigDecimal) value).setScale(scale).unscaledValue();
            if (unscaled.signum() < 0 && !signed) {
                throw new IllegalArgumentException(value + " is negative for an unsigned picture");
            }
            String magnitude = unscaled.abs().toString();
            if (magnitude.length() > digits) {
                throw new IllegalArgumentException(value + " exceeds " + digits + " digits");
            }
            String padded = "0".repeat(digits - magnitude.length()) + magnitude;
            int sign = !signed ? UNSIGNED : unscaled.signum() < 0 ? NEGATIVE : POSITIVE;
            switch (usage) {
                case DISPLAY -> encodeZoned(padded, sign, record, offset);
                case PACKED -> encodePacked(padded, sign, record, offset);
                case BINARY -> encodeBinary(unscaled, record, offset);
            }
        }

        private BigInteger decodeZoned(byte[] record, int offset) {
            StringBuilder number = new StringBuilder(digits + 1);
            int last = offset + digits - 1;
            for (int i = offset; i <= last; i++) {
                int zone = (record[i] >> 4) & 0xF;
                int digit = record[i] & 0xF;
                boolean zoneOk = zone == UNSIGNED || (i == last && signed && (zone == POSITIVE || zone == NEGATIVE));
                if (!zoneOk || digit > 9) {
                    throw new IllegalArgumentException(String.format("invalid zoned decimal byte %02X at offset %d", record[i], i));
                }
                if (i == last && zone == NEGATIVE) {
                    number.insert(0, '-');
                }
                number.append(digit);
            }
            return new BigInteger(number.toString());
        }

        private static void encodeZoned(String padded, int sign, byte[] record, int offset) {
            for (int i = 0; i < padded.length(); i++) {
                int zone = i == padded.length() - 1 ? sign : UNSIGNED;
                record[offset + i] = (byte) (zone << 4 | (padded.charAt(i) - '0'));
            }
        }

        private BigInteger decodePacked(byte[] record, int offset) {
            StringBuilder number = new StringBuilder();
            int length = length();
            for (int i = 0; i < length; i++) {
                int high = (record[offset + i] >> 4) & 0xF;
                int low = record[offset + i] & 0xF;
                number.append(high);
                if (i < length - 1) {
                    number.append(low);
                } else if (low == NEGATIVE) {
                    number.insert(0, '-');
                } else if (low != POSITIVE && low != UNSIGNED) {
                    throw new IllegalArgumentException(String.format("invalid packed sign nibble %X at offset %d", low, offset + i));
                }
            }
            return new BigInteger(number.toString());
        }

        private void encodePacked(String padded, int sign, byte[] record, int offset) {
            String nibbles = (padded.length() % 2 == 0 ? "0" : "") + padded;
            for (int i = 0; i < length(); i++) {
                int high = nibbles.charAt(2 * i) - '0';
                int low = 2 * i + 1 < nibbles.length() ? nibbles.charAt(2 * i + 1) - '0' : sign;
                record[offset + i] = (byte) (high << 4 | low);
            }
        }

        private void encodeBinary(BigInteger unscaled, byte[] record, int offset) {
            byte[] bytes = unscaled.toByteArray();
            byte fill = (byte) (unscaled.signum() < 0 ? 0xFF : 0x00);
            int length = length();
            int skip = Math.max(0, bytes.length - length);
            Arrays.fill(record, offset, offset + length, fill);
            System.arraycopy(bytes, skip, record, offset + length - (bytes.length - skip), bytes.length - skip);
        }
    }
}
