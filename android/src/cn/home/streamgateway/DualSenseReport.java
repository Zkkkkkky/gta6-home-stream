package cn.home.streamgateway;

import java.util.zip.CRC32;

/** Bluetooth DualSense trigger tests and validated Moonlight 0x5503 updates. */
final class DualSenseReport {
    static final int OFF = 0;
    static final int LEFT = 1;
    static final int RIGHT = 2;
    static final int BOTH = 3;

    // Moonlight DS_EFFECT_* flags match the controller's trigger validity bits.
    private static final int R2 = 0x04;
    private static final int L2 = 0x08;

    // Each block occupies 11 bytes. The fresh report supplies the trailing zeros.
    private static final byte[] RELEASE = {0x05};
    // Feedback: zones 3..9, strength 4/8 (encoded as 3 in each active 3-bit field).
    private static final byte[] RESISTANCE = {0x21, (byte) 0xf8, 0x03, 0, (byte) 0xb6, 0x6d, 0x1b};
    // Weapon: stop at zone 4, break at zone 6, strength 3/8.
    private static final byte[] CLICK = {0x25, 0x50, 0, 0x02};

    private DualSenseReport() {}

    static byte[] build(int mode, int sequence) {
        byte[] left = RELEASE;
        byte[] right = RELEASE;
        switch (mode) {
            case OFF: break;
            case LEFT: left = RESISTANCE; break;
            case RIGHT: right = RESISTANCE; break;
            case BOTH: left = right = CLICK; break;
            default: throw new IllegalArgumentException("Unknown trigger test");
        }
        return frame(L2 | R2, left, right, sequence);
    }

    /**
     * A missing flag preserves that trigger's previous state. An invalid effect
     * on a selected trigger releases it instead of leaving old resistance on.
     * Returns null for a message with no trigger update.
     */
    static byte[] buildGame(int flags, int leftType, int rightType, byte[] left, byte[] right, int seq) {
        if (flags < 0 || flags > 0xff || (flags & (L2 | R2)) == 0) return null;
        return frame(flags & (L2 | R2),
                (flags & L2) != 0 ? effect(leftType, left) : null,
                (flags & R2) != 0 ? effect(rightType, right) : null, seq);
    }

    private static byte[] effect(int type, byte[] parameters) {
        // Only Tequila's Feedback, Weapon and Vibration formats are accepted.
        // Explicit Off (0x05), unknown and firmware test modes all become a clean release.
        if (type != 0x21 && type != 0x25 && type != 0x26) return RELEASE;
        if (parameters == null || parameters.length != 10) return RELEASE;
        byte[] block = new byte[11];
        block[0] = (byte) type;
        System.arraycopy(parameters, 0, block, 1, 10);
        int zones = (block[1] & 0xff) | ((block[2] & 0xff) << 8);

        if (type == 0x25) {
            // Two distinct stops in zones 2..8, then strength minus one (0..7).
            if ((zones & ~0x1fc) != 0 || Integer.bitCount(zones) != 2 ||
                    (block[3] & 0xff) > 7) return RELEASE;
            for (int i = 4; i < block.length; i++) {
                if (block[i] != 0) return RELEASE;
            }
            return block;
        }

        // Ten active bits, ten little-endian 3-bit levels. Reject unused bits
        // and strengths on inactive zones. Only Vibration has a frequency.
        if (zones == 0 || zones > 0x3ff || block[7] != 0 || block[8] != 0 || block[10] != 0 ||
                (type == 0x26) != (block[9] != 0)) return RELEASE;
        int levels = (block[3] & 0xff) | ((block[4] & 0xff) << 8)
                | ((block[5] & 0xff) << 16) | (block[6] << 24);
        for (int i = 0; i < 10; i++) {
            if ((zones & (1 << i)) == 0 && (levels & 7) != 0) return RELEASE;
            levels >>>= 3;
        }
        return levels == 0 ? block : RELEASE;
    }

    private static byte[] frame(int flags, byte[] left, byte[] right, int sequence) {
        // Bluetooth framing per Linux hid-playstation. Only the two trigger
        // validity flags are set, including for explicit releases.
        byte[] report = new byte[78];
        report[0] = 0x31;
        report[1] = (byte) ((sequence & 15) << 4);
        report[2] = 0x10;
        report[3] = (byte) flags;
        if (right != null) System.arraycopy(right, 0, report, 13, right.length);
        if (left != null) System.arraycopy(left, 0, report, 24, left.length);

        CRC32 crc = new CRC32();
        crc.update(0xa2); // Bluetooth HID output prefix, excluded from the 78-byte report.
        crc.update(report, 0, 74);
        long value = crc.getValue();
        for (int i = 0; i < 4; i++) {
            report[74 + i] = (byte) (value >>> (8 * i));
        }
        return report;
    }
}
