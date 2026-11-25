import Flutter
import UIKit
import PhotosUI

@main
@objc class AppDelegate: FlutterAppDelegate, FlutterImplicitEngineDelegate, PHPickerViewControllerDelegate {
  private var imageResult: FlutterResult?
  override func application(
    _ application: UIApplication,
    didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]?
  ) -> Bool {
    return super.application(application, didFinishLaunchingWithOptions: launchOptions)
  }

  func didInitializeImplicitFlutterEngine(_ engineBridge: FlutterImplicitEngineBridge) {
    GeneratedPluginRegistrant.register(with: engineBridge.pluginRegistry)
    let channel = FlutterMethodChannel(name: "slon/platform", binaryMessenger: engineBridge.applicationRegistrar.messenger())
    channel.setMethodCallHandler { [weak self] call, result in
      guard let self = self else { result(FlutterError(code: "unavailable", message: nil, details: nil)); return }
      switch call.method {
      case "openUrl":
        guard let text = call.arguments as? String, let url = URL(string: text),
              ["http", "https"].contains(url.scheme?.lowercased() ?? "") else {
          result(FlutterError(code: "url", message: "Недопустимая ссылка", details: nil)); return
        }
        UIApplication.shared.open(url) { opened in
          if opened { result(nil) } else { result(FlutterError(code: "url", message: "Не удалось открыть ссылку", details: nil)) }
        }
      case "clipboardImage":
        if let data = UIPasteboard.general.image?.pngData() { result(FlutterStandardTypedData(bytes: data)) }
        else { result(nil) }
      case "pickImage":
        guard self.imageResult == nil else { result(FlutterError(code: "busy", message: "Выбор уже открыт", details: nil)); return }
        guard let window = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene }).flatMap({ $0.windows }).first(where: { $0.isKeyWindow }),
              let controller = window.rootViewController else {
          result(FlutterError(code: "image", message: "Не удалось открыть фотографии", details: nil)); return
        }
        var configuration = PHPickerConfiguration()
        configuration.filter = .images
        configuration.selectionLimit = 1
        let picker = PHPickerViewController(configuration: configuration)
        picker.delegate = self
        self.imageResult = result
        controller.present(picker, animated: true)
      default: result(FlutterMethodNotImplemented)
      }
    }
  }

  func picker(_ picker: PHPickerViewController, didFinishPicking results: [PHPickerResult]) {
    picker.dismiss(animated: true)
    guard let result = imageResult else { return }
    imageResult = nil
    guard let provider = results.first?.itemProvider else { result(nil); return }
    guard provider.canLoadObject(ofClass: UIImage.self) else {
      result(FlutterError(code: "image", message: "Не удалось прочитать изображение", details: nil)); return
    }
    provider.loadObject(ofClass: UIImage.self) { object, error in
      let data = (object as? UIImage)?.pngData()
      DispatchQueue.main.async {
        if let data = data { result(FlutterStandardTypedData(bytes: data)) }
        else { result(FlutterError(code: "image", message: error?.localizedDescription ?? "Не удалось прочитать изображение", details: nil)) }
      }
    }
  }
}
