package com.carddemo.vsam;

public record Column(String name, Field field, SqlType type) {

    public Object decode(byte[] record) {
        return type.fromCobol(field.decode(record));
    }

    public void encode(Object value, byte[] record) {
        field.encode(type.toCobol(value), record);
    }
}
