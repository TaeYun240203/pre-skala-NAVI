// swift-tools-version: 5.10
import PackageDescription

let package = Package(
    name: "SkalaCore",
    platforms: [.iOS(.v17), .macOS(.v14)],
    products: [.library(name: "SkalaCore", targets: ["SkalaCore"])],
    targets: [
        .target(name: "SkalaCore"),
        .testTarget(name: "SkalaCoreTests", dependencies: ["SkalaCore"]),
    ],
    swiftLanguageVersions: [.v5]
)
