package com.carddemo.vsam;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** Reads KSDS clusters and their alternate indexes from an IDCAMS {@code LISTCAT ALL} listing. */
public final class Listcat {

    public record Ksds(String cluster, int keyOffset, int keyLength, int recordLength, List<AlternateIndex> alternateIndexes) {}

    public record AlternateIndex(String name, int keyOffset, int keyLength, boolean unique) {}

    private static final Pattern ENTRY = Pattern.compile("^.(CLUSTER|AIX|DATA|INDEX|PATH|NONVSAM) -+ (\\S+)");
    private static final Pattern ASSOCIATION = Pattern.compile("^\\s+(CLUSTER|AIX)-+(\\S+)");
    private static final Pattern NUMBER = Pattern.compile("\\b(KEYLEN|RKP|AXRKP|MAXLRECL)-+(\\d+)");
    private static final Pattern KEY_TYPE = Pattern.compile("\\b(UNIQUEKEY|NONUNIQKEY)\\b");

    private Listcat() {}

    public static Map<String, Ksds> parse(String listing) {
        Map<String, Map<String, String>> dataAttributes = new HashMap<>();
        Map<String, String> dataOwner = new HashMap<>();
        Map<String, String> aixBase = new LinkedHashMap<>();
        List<String> clusters = new ArrayList<>();
        String type = "", name = "";
        for (String line : listing.split("\\R")) {
            Matcher entry = ENTRY.matcher(line);
            if (entry.find()) {
                type = entry.group(1);
                name = entry.group(2);
                if (type.equals("CLUSTER")) clusters.add(name);
                continue;
            }
            Matcher association = ASSOCIATION.matcher(line);
            if (type.equals("AIX") && association.find() && association.group(1).equals("CLUSTER")) {
                aixBase.put(name, association.group(2));
            }
            if (!type.equals("DATA")) {
                continue;
            }
            if (association.reset().find()) {
                dataOwner.put(name, association.group(2));
            }
            Map<String, String> attributes = dataAttributes.computeIfAbsent(name, k -> new HashMap<>());
            for (Matcher m = NUMBER.matcher(line); m.find(); ) attributes.put(m.group(1), m.group(2));
            for (Matcher m = KEY_TYPE.matcher(line); m.find(); ) attributes.put("KEYTYPE", m.group(1));
        }

        Map<String, Map<String, String>> byOwner = new HashMap<>();
        dataOwner.forEach((data, owner) -> byOwner.put(owner, dataAttributes.get(data)));
        Map<String, Ksds> result = new LinkedHashMap<>();
        for (String cluster : clusters) {
            Map<String, String> data = require(byOwner, cluster);
            List<AlternateIndex> alternateIndexes = aixBase.entrySet().stream()
                    .filter(e -> e.getValue().equals(cluster))
                    .map(e -> {
                        Map<String, String> aix = require(byOwner, e.getKey());
                        return new AlternateIndex(e.getKey(), number(aix, "AXRKP"), number(aix, "KEYLEN"),
                                switch (aix.get("KEYTYPE")) {
                                    case "UNIQUEKEY" -> true;
                                    case "NONUNIQKEY" -> false;
                                    case null, default -> throw new IllegalArgumentException(e.getKey() + " has no key type");
                                });
                    })
                    .toList();
            result.put(cluster, new Ksds(cluster, number(data, "RKP"), number(data, "KEYLEN"), number(data, "MAXLRECL"), alternateIndexes));
        }
        return result;
    }

    private static Map<String, String> require(Map<String, Map<String, String>> byOwner, String owner) {
        Map<String, String> data = byOwner.get(owner);
        if (data == null) throw new IllegalArgumentException("no DATA component for " + owner);
        return data;
    }

    private static int number(Map<String, String> attributes, String key) {
        String value = attributes.get(key);
        if (value == null) throw new IllegalArgumentException("missing " + key + " in " + attributes);
        return Integer.parseInt(value);
    }
}
