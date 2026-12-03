package com.carddemo.vsam;

import java.math.BigDecimal;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.format.DateTimeFormatter;
import java.util.Optional;

/**
 * The Postgres column type for a copybook field, and the conversion between the decoded COBOL value
 * ({@link String} or {@link BigDecimal}) and the JDBC value.
 */
public sealed interface SqlType {

    String ddl();

    /** A CHECK expression for the range the picture allows when the SQL type alone allows more. */
    Optional<String> check(String column);

    boolean nullable();

    Class<?> javaType();

    Object fromCobol(Object cobol);

    Object toCobol(Object value);

    /** What a PIC X field holds when the copybook name says more than the picture can. */
    enum Semantic { DATE, TIMESTAMP }

    static SqlType of(Pic pic, Semantic semantic) {
        return switch (pic) {
            case Pic.Alphanumeric x when semantic == null -> new Text(x.length());
            case Pic.Alphanumeric x when semantic == Semantic.DATE && x.length() == 10 -> new Date();
            case Pic.Alphanumeric x when semantic == Semantic.TIMESTAMP && x.length() == 26 -> new Timestamp();
            case Pic.Numeric n when semantic == null && n.scale() == 0 && n.digits() <= 18 -> new Int(n.digits(), n.signed());
            case Pic.Numeric n when semantic == null -> new Decimal(n.digits(), n.scale(), n.signed());
            default -> throw new IllegalArgumentException(semantic + " does not fit " + pic);
        };
    }

    /** Trailing spaces are padding, so they are trimmed on decode and restored on encode. */
    record Text(int length) implements SqlType {
        public String ddl() { return "varchar(" + length + ")"; }
        public Optional<String> check(String column) { return Optional.empty(); }
        public boolean nullable() { return false; }
        public Class<?> javaType() { return String.class; }
        public Object fromCobol(Object cobol) { return ((String) cobol).replaceFirst(" +$", ""); }
        public Object toCobol(Object value) { return value; }
    }

    record Int(int digits, boolean signed) implements SqlType {
        public String ddl() { return digits <= 4 ? "smallint" : digits <= 9 ? "integer" : "bigint"; }
        public Optional<String> check(String column) {
            String max = "9".repeat(digits);
            return Optional.of(column + " between " + (signed ? "-" + max : "0") + " and " + max);
        }
        public boolean nullable() { return false; }
        public Class<?> javaType() { return digits <= 9 ? Integer.class : Long.class; }
        public Object fromCobol(Object cobol) {
            BigDecimal number = (BigDecimal) cobol;
            return digits <= 9 ? (Object) number.intValueExact() : (Object) number.longValueExact();
        }
        public Object toCobol(Object value) { return BigDecimal.valueOf(((Number) value).longValue()); }
    }

    record Decimal(int precision, int scale, boolean signed) implements SqlType {
        public String ddl() { return "numeric(" + precision + "," + scale + ")"; }
        public Optional<String> check(String column) { return signed ? Optional.empty() : Optional.of(column + " >= 0"); }
        public boolean nullable() { return false; }
        public Class<?> javaType() { return BigDecimal.class; }
        public Object fromCobol(Object cobol) { return cobol; }
        public Object toCobol(Object value) { return value; }
    }

    /** A blank PIC X(10) is a missing date, so the column is nullable. */
    record Date() implements SqlType {
        public String ddl() { return "date"; }
        public Optional<String> check(String column) { return Optional.empty(); }
        public boolean nullable() { return true; }
        public Class<?> javaType() { return LocalDate.class; }
        public Object fromCobol(Object cobol) {
            String text = (String) cobol;
            return text.isBlank() ? null : LocalDate.parse(text);
        }
        public Object toCobol(Object value) { return value == null ? "" : value.toString(); }
    }

    /** DB2-style {@code yyyy-MM-dd HH:mm:ss.SSSSSS}; a blank PIC X(26) is a missing timestamp. */
    record Timestamp() implements SqlType {
        private static final DateTimeFormatter FORMAT = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss.SSSSSS");

        public String ddl() { return "timestamp(6)"; }
        public Optional<String> check(String column) { return Optional.empty(); }
        public boolean nullable() { return true; }
        public Class<?> javaType() { return LocalDateTime.class; }
        public Object fromCobol(Object cobol) {
            String text = (String) cobol;
            return text.isBlank() ? null : LocalDateTime.parse(text, FORMAT);
        }
        public Object toCobol(Object value) { return value == null ? "" : FORMAT.format((LocalDateTime) value); }
    }
}
