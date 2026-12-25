import CryptoKit
import Foundation

@main enum TestMacUpdate {
    static func main() throws {
        let args = CommandLine.arguments
        let manifest = try Data(contentsOf: URL(fileURLWithPath: args[1]))
        let archive = URL(fileURLWithPath: args[2])
        let update = try MacUpdate.verified(manifest, publicKey: args[3])
        try update.verifyArchive(archive)

        precondition(!update.isNewer(than: update.version))
        precondition(!update.isNewer(than: "9999.0.0"))
        precondition(MacUpdate(version: "1.10.0", sha256: "").isNewer(than: "1.9.9"))
        precondition(MacUpdate.versionParts("01.2.3") == nil)
        let otherKey = Curve25519.Signing.PrivateKey().publicKey.rawRepresentation.base64EncodedString()
        precondition((try? MacUpdate.verified(manifest, publicKey: otherKey)) == nil)

        let tampered = archive.deletingLastPathComponent().appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: tampered) }
        try Data("changed archive".utf8).write(to: tampered)
        precondition((try? update.verifyArchive(tampered)) == nil)
        print("Verified release signature, version comparisons, and archive integrity.")
    }
}
