import CryptoKit
import Foundation

struct MacUpdate: Decodable {
    let version: String
    let sha256: String

    static func versionParts(_ version: String) -> [Int]? {
        let parts = version.split(separator: ".", omittingEmptySubsequences: false)
        guard parts.count == 3 else { return nil }
        let numbers = parts.compactMap { Int($0) }
        return numbers.count == 3 && numbers.map(String.init).joined(separator: ".") == version
            && numbers.allSatisfy { $0 >= 0 } ? numbers : nil
    }

    func isNewer(than installed: String) -> Bool {
        guard let previous = Self.versionParts(installed), let next = Self.versionParts(version) else { return false }
        return previous.lexicographicallyPrecedes(next)
    }

    static func verified(_ data: Data, publicKey: String) throws -> MacUpdate {
        struct SignedManifest: Decodable {
            let manifest: Data
            let signature: Data
        }
        let envelope = try JSONDecoder().decode(SignedManifest.self, from: data)
        guard let key = Data(base64Encoded: publicKey),
              try Curve25519.Signing.PublicKey(rawRepresentation: key)
                .isValidSignature(envelope.signature, for: envelope.manifest) else {
            throw UpdateError.verification
        }
        let update = try JSONDecoder().decode(Self.self, from: envelope.manifest)
        guard versionParts(update.version) != nil,
              update.sha256.utf8.count == 64,
              update.sha256.utf8.allSatisfy({ (48...57).contains($0) || (97...102).contains($0) }) else {
            throw UpdateError.verification
        }
        return update
    }

    func verifyArchive(_ archive: URL) throws {
        let bytes = try Data(contentsOf: archive, options: .mappedIfSafe)
        let digest = SHA256.hash(data: bytes).map { String(format: "%02x", $0) }.joined()
        guard digest == sha256 else { throw UpdateError.verification }
    }
}

enum UpdateError: LocalizedError {
    case verification
    case unavailable
    case unpack

    var errorDescription: String? {
        switch self {
        case .verification: "The update could not be verified."
        case .unavailable: "The release is unavailable. For a private repository, sign in with GitHub CLI (gh auth login)."
        case .unpack: "The update installer could not be opened."
        }
    }
}

enum UpdateFeed {
    private static let repo = "chrisj1259/multflow"
    private static let archiveName = "multflow-macos.zip"
    private static let manifestName = "multflow-macos-update.json"

    static func latest(publicKey: String) async throws -> MacUpdate {
        let folder = try temporaryFolder()
        defer { try? FileManager.default.removeItem(at: folder) }
        let file = folder.appendingPathComponent(manifestName)
        try await fetch(manifestName, tag: nil, to: file)
        return try MacUpdate.verified(Data(contentsOf: file), publicKey: publicKey)
    }

    /// The caller owns the returned temporary directory and its extracted installer.
    static func stage(_ update: MacUpdate) async throws -> URL {
        let folder = try temporaryFolder()
        do {
            let archive = folder.appendingPathComponent(archiveName)
            try await fetch(archiveName, tag: "v" + update.version, to: archive)
            try update.verifyArchive(archive)
            try run("/usr/bin/ditto", ["-x", "-k", archive.path, folder.path], error: .unpack)
            return folder
        } catch {
            try? FileManager.default.removeItem(at: folder)
            throw error
        }
    }

    private static func temporaryFolder() throws -> URL {
        let folder = FileManager.default.temporaryDirectory
            .appendingPathComponent("multflow-update-" + UUID().uuidString, isDirectory: true)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: false,
                                                attributes: [.posixPermissions: 0o700])
        return folder
    }

    private static func fetch(_ name: String, tag: String?, to file: URL) async throws {
        let path = tag.map { "download/\($0)" } ?? "latest/download"
        let url = URL(string: "https://github.com/\(repo)/releases/\(path)/\(name)")!
        let config = URLSessionConfiguration.ephemeral
        config.timeoutIntervalForRequest = 20
        config.timeoutIntervalForResource = 90
        let session = URLSession(configuration: config)
        defer { session.finishTasksAndInvalidate() }
        let (download, response) = try await session.download(from: url)
        switch (response as? HTTPURLResponse)?.statusCode {
        case 200:
            try FileManager.default.moveItem(at: download, to: file)
        case 404:
            // gh supplies its own credentials for private releases. The app never reads the token.
            let locations = ["/opt/homebrew/bin/gh", "/usr/local/bin/gh"]
            guard let gh = locations.first(where: FileManager.default.isExecutableFile(atPath:)) else {
                throw UpdateError.unavailable
            }
            var args = ["release", "download"]
            if let tag { args.append(tag) }
            args += ["--repo", repo, "--pattern", name, "--output", file.path]
            try run(gh, args, error: .unavailable)
        default:
            throw UpdateError.unavailable
        }
    }

    private static func run(_ executable: String, _ arguments: [String], error: UpdateError) throws {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: executable)
        process.arguments = arguments
        process.standardInput = FileHandle.nullDevice
        process.standardOutput = FileHandle.nullDevice
        process.standardError = FileHandle.nullDevice
        try process.run()
        process.waitUntilExit()
        guard process.terminationStatus == 0 else { throw error }
    }
}
