// swift-tools-version: 5.9
import PackageDescription

let package = Package(
    name: "slon_ios",
    platforms: [.iOS(.v15)],
    products: [.library(name: "slon-ios", targets: ["slon_ios"])],
    dependencies: [.package(name: "FlutterFramework", path: "../FlutterFramework")],
    targets: [
        .target(
            name: "slon_ios",
            dependencies: [.product(name: "FlutterFramework", package: "FlutterFramework")]
        ),
    ]
)
