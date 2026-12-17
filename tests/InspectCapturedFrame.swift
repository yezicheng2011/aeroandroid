import Foundation

@main
struct InspectCapturedFrame {
    static func main() throws {
        for path in CommandLine.arguments.dropFirst() {
            let packet = try Data(contentsOf: URL(fileURLWithPath: path))
            guard let header = decodeSurfacePacketHeader(packet.prefix(5)), header.type == 1,
                  Int(header.length) == packet.count - 5 else {
                throw GraphicsProtocolFailure(message: "Invalid captured packet")
            }
            let frame = try SurfaceFrame.decode(packet.subdata(in: 5..<packet.count))
            print("PASS: captured Guest frame decoded: \(frame.width)x\(frame.height), \(frame.pixels.count) RGBA bytes, timestamp \(frame.timestamp)")
        }
    }
}
