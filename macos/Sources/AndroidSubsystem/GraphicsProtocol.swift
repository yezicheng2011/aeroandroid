import Compression
import Foundation

struct GraphicsProtocolFailure: LocalizedError { let message: String; var errorDescription: String? { message } }

struct SurfaceFrame {
    let width: Int
    let height: Int
    let rowBytes: Int
    let timestamp: UInt64
    let pixels: Data
    static let maximumPayload = 24 + 2560 * 2560 * 4
    static let maximumPixels = 2560 * 2560 * 4
    static func decode(_ payload: Data) throws -> SurfaceFrame {
        try decode(payload, compressed: false)
    }
    static func decode(_ payload: Data, compressed: Bool) throws -> SurfaceFrame {
        let header = compressed ? 24 : 20
        guard payload.count >= header else { throw GraphicsProtocolFailure(message: L10n.t("gfx.header_short")) }
        let width = Int(payload.u32(at: 0)), height = Int(payload.u32(at: 4))
        let stride = Int(payload.u32(at: 8))
        guard (64...2560).contains(width), (64...2560).contains(height), stride == width * 4 else {
            throw GraphicsProtocolFailure(message: L10n.t("gfx.frame_size"))
        }
        let expected = stride * height
        guard expected <= maximumPixels else { throw GraphicsProtocolFailure(message: L10n.t("gfx.frame_size")) }
        let pixels: Data
        if compressed {
            let rawSize = Int(payload.u32(at: 20))
            guard rawSize == expected, payload.count > header else {
                throw GraphicsProtocolFailure(message: L10n.t("gfx.frame_size"))
            }
            pixels = try inflateZlib(payload.subdata(in: header..<payload.count), expected: rawSize)
        } else {
            guard payload.count == header + expected else {
                throw GraphicsProtocolFailure(message: L10n.t("gfx.frame_size"))
            }
            pixels = payload.subdata(in: header..<payload.count)
        }
        return SurfaceFrame(width: width, height: height, rowBytes: stride,
                            timestamp: payload.u64(at: 12), pixels: pixels)
    }
    /// Decompress one zlib-wrapped frame. Apple's NSData zlib decoder rejects the
    /// streams Java Deflater writes, so the raw deflate payload is inflated with
    /// Compression and then checked against the zlib Adler-32 trailer.
    static func inflateZlib(_ zlib: Data, expected: Int) throws -> Data {
        guard expected > 0, expected <= maximumPixels, zlib.count >= 6 else {
            throw GraphicsProtocolFailure(message: L10n.t("gfx.frame_zlib"))
        }
        let cmf = zlib[zlib.startIndex], flg = zlib[zlib.startIndex + 1]
        guard cmf & 0x0f == 8, (Int(cmf) << 8 | Int(flg)) % 31 == 0, flg & 0x20 == 0 else {
            throw GraphicsProtocolFailure(message: L10n.t("gfx.frame_zlib"))
        }
        let deflate = zlib.subdata(in: (zlib.startIndex + 2)..<(zlib.endIndex - 4))
        var output = Data(count: expected)
        let decoded = output.withUnsafeMutableBytes { destination -> Int in
            deflate.withUnsafeBytes { source -> Int in
                guard let destinationBase = destination.bindMemory(to: UInt8.self).baseAddress,
                      let sourceBase = source.bindMemory(to: UInt8.self).baseAddress else { return 0 }
                return compression_decode_buffer(destinationBase, expected, sourceBase, deflate.count, nil, COMPRESSION_ZLIB)
            }
        }
        guard decoded == expected, adler32(output) == zlib.u32(at: zlib.count - 4) else {
            throw GraphicsProtocolFailure(message: L10n.t("gfx.frame_zlib"))
        }
        return output
    }
    static func adler32(_ data: Data) -> UInt32 {
        var a: UInt32 = 1, b: UInt32 = 0
        data.withUnsafeBytes { bytes in
            var offset = 0
            while offset < bytes.count {
                let end = min(offset + 5552, bytes.count)
                while offset < end {
                    a += UInt32(bytes[offset])
                    b += a
                    offset += 1
                }
                a %= 65521
                b %= 65521
            }
        }
        return (b << 16) | a
    }
}

extension Data {
    func u32(at offset: Int) -> UInt32 {
        let start = startIndex + offset
        return (UInt32(self[start]) << 24) | (UInt32(self[start + 1]) << 16)
            | (UInt32(self[start + 2]) << 8) | UInt32(self[start + 3])
    }
    func u64(at offset: Int) -> UInt64 {
        (UInt64(u32(at: offset)) << 32) | UInt64(u32(at: offset + 4))
    }
}
