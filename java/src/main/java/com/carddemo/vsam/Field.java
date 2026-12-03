package com.carddemo.vsam;

/** An elementary copybook item at a fixed byte offset in its record. */
public record Field(String name, int offset, Pic pic, String picture) {

    public int length() {
        return pic.length();
    }

    public Object decode(byte[] record) {
        return pic.decode(record, offset);
    }

    public void encode(Object value, byte[] record) {
        pic.encode(value, record, offset);
    }
}
