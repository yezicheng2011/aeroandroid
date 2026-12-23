package dev.dan.androidsubsystem;
import java.io.ByteArrayOutputStream;
import java.io.DataOutputStream;
import java.io.IOException;
import java.util.zip.Deflater;

/** Pure-Java wire framing, independently tested against the Swift decoder. */
public final class SurfaceWire {
    public static final int TYPE_RGBA = 1;
    public static final int TYPE_ZLIB = 2;
    private SurfaceWire() { }
    public static void checkSize(int width, int height, byte[] pixels) {
        if (width < 64 || width > 2560 || height < 64 || height > 2560 || pixels.length != width * height * 4) {
            throw new IllegalArgumentException("Invalid RGBA surface frame");
        }
    }
    public static void writeFrame(DataOutputStream output, int width, int height, long timestamp, byte[] pixels) throws IOException {
        checkSize(width, height, pixels);
        output.writeByte(TYPE_RGBA); output.writeInt(20 + pixels.length);
        output.writeInt(width); output.writeInt(height); output.writeInt(width * 4); output.writeLong(timestamp);
        output.write(pixels); output.flush();
    }
    /** zlib-wrapped deflate of the same packed RGBA bytes. Header is 24 bytes. */
    public static void writeZlibFrame(DataOutputStream output, int width, int height, long timestamp,
                                      byte[] pixels, byte[] zlib) throws IOException {
        checkSize(width, height, pixels);
        if (zlib == null || zlib.length < 6) throw new IllegalArgumentException("Invalid zlib surface frame");
        output.writeByte(TYPE_ZLIB); output.writeInt(24 + zlib.length);
        output.writeInt(width); output.writeInt(height); output.writeInt(width * 4); output.writeLong(timestamp);
        output.writeInt(pixels.length);
        output.write(zlib); output.flush();
    }
    public static byte[] deflate(Deflater deflater, byte[] pixels, byte[] scratch) {
        deflater.reset();
        deflater.setInput(pixels);
        deflater.finish();
        ByteArrayOutputStream packed = null;
        int offset = 0;
        while (!deflater.finished()) {
            int wrote = deflater.deflate(scratch);
            if (wrote <= 0) return null;
            if (packed == null && deflater.finished()) {
                byte[] exact = new byte[wrote];
                System.arraycopy(scratch, 0, exact, 0, wrote);
                return exact;
            }
            if (packed == null) packed = new ByteArrayOutputStream(pixels.length / 4);
            packed.write(scratch, 0, wrote);
            offset += wrote;
            if (offset >= pixels.length) return null;   // compressed form is not smaller
        }
        return packed == null ? new byte[0] : packed.toByteArray();
    }
}
