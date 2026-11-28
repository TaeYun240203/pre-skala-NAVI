// swift-tools-version: 5.10
import PackageDescription

let package = Package(
    name: "DeskCore",
    platforms: [.macOS(.v14)],
    products: [.library(name: "DeskCore", targets: ["DeskCore"])],
    targets: [
        .target(name: "DeskCore"),
        .testTarget(name: "DeskCoreTests", dependencies: ["DeskCore"])
    ],
    swiftLanguageVersions: [.v5]
)
