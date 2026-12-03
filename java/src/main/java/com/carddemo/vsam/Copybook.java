package com.carddemo.vsam;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * A single-record COBOL copybook: its named elementary fields and total record length.
 * FILLER items take up bytes but are not fields.
 */
public record Copybook(String name, List<Field> fields, int length) {

    private static final Pattern PIC_SYMBOL = Pattern.compile("([SVX9])(?:\\((\\d+)\\))?");
    private static final Set<String> PACKED = Set.of("COMP-3", "COMPUTATIONAL-3", "PACKED-DECIMAL");
    private static final Set<String> BINARY = Set.of("COMP", "COMP-4", "COMPUTATIONAL", "COMPUTATIONAL-4", "BINARY");
    private static final Set<String> UNSUPPORTED = Set.of("REDEFINES", "OCCURS", "SIGN", "SYNC", "SYNCHRONIZED", "JUSTIFIED", "RENAMES");

    public static Copybook read(Path file) throws IOException {
        String name = file.getFileName().toString().replaceFirst("\\.[^.]*$", "");
        return parse(name, Files.readString(file));
    }

    public static Copybook parse(String name, String source) {
        List<Field> fields = new ArrayList<>();
        int offset = 0;
        boolean seenRecord = false;
        for (String entry : entries(source)) {
            List<String> tokens = List.of(entry.trim().split("\\s+"));
            int level = Integer.parseInt(tokens.get(0));
            if (level == 88) {
                continue;
            }
            if (level == 1 || level == 77) {
                if (seenRecord) {
                    throw unsupported(name, "more than one record in " + entry);
                }
                seenRecord = true;
            }
            Field field = field(name, tokens, offset);
            if (field == null) {
                continue;
            }
            offset += field.length();
            if (!isFiller(field.name())) {
                fields.add(field);
            }
        }
        return new Copybook(name, List.copyOf(fields), offset);
    }

    private static Field field(String copybook, List<String> tokens, int offset) {
        String name = tokens.size() > 1 && !isKeyword(tokens.get(1)) ? tokens.get(1) : "FILLER";
        String picture = null;
        String usageClause = null;
        for (int i = 1; i < tokens.size(); i++) {
            String token = tokens.get(i);
            if (token.equals("PIC") || token.equals("PICTURE")) {
                i += tokens.get(i + 1).equals("IS") ? 2 : 1;
                picture = tokens.get(i);
            } else if (PACKED.contains(token) || BINARY.contains(token)) {
                usageClause = token;
            } else if (UNSUPPORTED.contains(token)) {
                throw unsupported(copybook, token + " on " + name);
            } else if (token.equals("VALUE") || token.equals("VALUES")) {
                break;
            }
        }
        if (picture == null) {
            return null;
        }
        Pic.Usage usage = usageClause == null ? Pic.Usage.DISPLAY
                : PACKED.contains(usageClause) ? Pic.Usage.PACKED : Pic.Usage.BINARY;
        String declared = usageClause == null ? picture : picture + " " + usageClause;
        return new Field(name, offset, pic(copybook, name, picture, usage), declared);
    }

    private static Pic pic(String copybook, String name, String picture, Pic.Usage usage) {
        boolean signed = false, afterPoint = false;
        int alphanumeric = 0, integerDigits = 0, scale = 0;
        Matcher m = PIC_SYMBOL.matcher(picture);
        int position = 0;
        while (position < picture.length()) {
            if (!m.find(position) || m.start() != position) {
                throw unsupported(copybook, "PIC " + picture + " on " + name);
            }
            int count = m.group(2) == null ? 1 : Integer.parseInt(m.group(2));
            switch (m.group(1)) {
                case "S" -> signed = true;
                case "V" -> afterPoint = true;
                case "X" -> alphanumeric += count;
                default -> {
                    if (afterPoint) scale += count;
                    else integerDigits += count;
                }
            }
            position = m.end();
        }
        if (alphanumeric > 0) {
            if (signed || integerDigits + scale > 0 || usage != Pic.Usage.DISPLAY) {
                throw unsupported(copybook, "PIC " + picture + " on " + name);
            }
            return new Pic.Alphanumeric(alphanumeric);
        }
        return new Pic.Numeric(integerDigits + scale, scale, signed, usage);
    }

    /** Joins the program text area (columns 8-72) and splits it into period-terminated entries. */
    private static List<String> entries(String source) {
        StringBuilder text = new StringBuilder();
        for (String line : source.split("\\R")) {
            if (line.length() < 7 || line.charAt(6) == '*' || line.charAt(6) == '/') {
                continue;
            }
            text.append(line, 7, Math.min(line.length(), 72)).append(' ');
        }
        List<String> entries = new ArrayList<>();
        int start = 0;
        char quote = 0;
        for (int i = 0; i < text.length(); i++) {
            char c = text.charAt(i);
            if (quote != 0) {
                if (c == quote) quote = 0;
            } else if (c == '\'' || c == '"') {
                quote = c;
            } else if (c == '.' && (i + 1 == text.length() || Character.isWhitespace(text.charAt(i + 1)))) {
                String entry = text.substring(start, i).trim();
                if (!entry.isEmpty()) {
                    entries.add(entry);
                }
                start = i + 1;
            }
        }
        return entries;
    }

    private static boolean isKeyword(String token) {
        return token.equals("PIC") || token.equals("PICTURE") || token.equals("USAGE") || PACKED.contains(token) || BINARY.contains(token);
    }

    private static boolean isFiller(String name) {
        return name.equals("FILLER") || name.endsWith("-FILLER");
    }

    private static UnsupportedOperationException unsupported(String copybook, String what) {
        return new UnsupportedOperationException(copybook + ": unsupported " + what);
    }
}
