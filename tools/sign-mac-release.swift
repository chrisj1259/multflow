import CryptoKit
import Foundation

let args = CommandLine.arguments
if args.dropFirst() == ["generate"] {
    print(Curve25519.Signing.PrivateKey().rawRepresentation.base64EncodedString())
} else {
    guard let encoded = ProcessInfo.processInfo.environment["MULTFLOW_UPDATE_PRIVATE_KEY"],
          let bytes = Data(base64Encoded: encoded) else {
        fatalError("Set MULTFLOW_UPDATE_PRIVATE_KEY before signing.")
    }
    let key = try Curve25519.Signing.PrivateKey(rawRepresentation: bytes)
    if args.dropFirst() == ["public-key"] {
        print(key.publicKey.rawRepresentation.base64EncodedString())
    } else if args.count == 4 {
        let archive = try Data(contentsOf: URL(fileURLWithPath: args[1]), options: .mappedIfSafe)
        let sha256 = SHA256.hash(data: archive).map { String(format: "%02x", $0) }.joined()
        let manifest = try JSONSerialization.data(withJSONObject: ["version": args[2], "sha256": sha256])
        let envelope = try JSONEncoder().encode(["manifest": manifest, "signature": try key.signature(for: manifest)])
        try envelope.write(to: URL(fileURLWithPath: args[3]), options: .atomic)
    } else {
        fatalError("Usage: sign-mac-release.swift generate | public-key | ARCHIVE VERSION MANIFEST")
    }
}
