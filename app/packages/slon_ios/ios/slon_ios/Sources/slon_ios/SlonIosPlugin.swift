import Flutter
import UIKit
import PhotosUI
import AVFoundation

public final class SlonIosPlugin: NSObject, FlutterPlugin, PHPickerViewControllerDelegate {
  private var imageResult: FlutterResult?
  private var recorder: AVAudioRecorder?
  private var audioDirectory: URL {
    FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
  }
  private var activeAudio: URL { audioDirectory.appendingPathComponent("dictation-active.m4a") }
  private var pendingAudio: URL { audioDirectory.appendingPathComponent("dictation-pending.m4a") }

  private func firstResponder(in view: UIView) -> UIView? {
    if view.isFirstResponder { return view }
    for child in view.subviews {
      if let found = firstResponder(in: child) { return found }
    }
    return nil
  }

  private func isRussianKeyboard() -> Bool {
    let windows = UIApplication.shared.connectedScenes
      .compactMap { $0 as? UIWindowScene }
      .flatMap { $0.windows }
    let language = windows.compactMap { firstResponder(in: $0)?.textInputMode?.primaryLanguage }.first
    return language?.lowercased().split(separator: "-").first == "ru"
  }

  private func startRecording(_ result: @escaping FlutterResult) {
    AVAudioSession.sharedInstance().requestRecordPermission { [weak self] allowed in
      DispatchQueue.main.async {
        guard let self = self else { result(FlutterError(code: "audio", message: "Запись недоступна", details: nil)); return }
        guard allowed else { result(FlutterError(code: "permission", message: "Разреши доступ к микрофону в настройках SLON", details: nil)); return }
        do {
          guard self.recorder == nil, !FileManager.default.fileExists(atPath: self.pendingAudio.path) else {
            throw NSError(domain: "SLON", code: 1, userInfo: [NSLocalizedDescriptionKey: "Сначала обработай сохранённую запись"])
          }
          try FileManager.default.createDirectory(at: self.audioDirectory, withIntermediateDirectories: true)
          let session = AVAudioSession.sharedInstance()
          try session.setCategory(.playAndRecord, mode: .default, options: [.defaultToSpeaker, .allowBluetooth])
          try session.setActive(true)
          let audio = try AVAudioRecorder(url: self.activeAudio, settings: [
            AVFormatIDKey: Int(kAudioFormatMPEG4AAC),
            AVSampleRateKey: 16000,
            AVNumberOfChannelsKey: 1,
            AVEncoderBitRateKey: 48000,
          ])
          guard audio.record() else { throw NSError(domain: "SLON", code: 2, userInfo: [NSLocalizedDescriptionKey: "Не удалось начать запись"]) }
          self.recorder = audio
          result(nil)
        } catch { result(FlutterError(code: "audio", message: error.localizedDescription, details: nil)) }
      }
    }
  }
  public static func register(with registrar: FlutterPluginRegistrar) {
    let channel = FlutterMethodChannel(name: "slon/platform", binaryMessenger: registrar.messenger())
    registrar.addMethodCallDelegate(SlonIosPlugin(), channel: channel)
  }

  public func handle(_ call: FlutterMethodCall, result: @escaping FlutterResult) {
    DispatchQueue.main.async {
      switch call.method {
      case "isRussianKeyboard": result(self.isRussianKeyboard())
      case "startDictation": self.startRecording(result)
      case "stopDictation":
        guard let audio = self.recorder else { result(FileManager.default.fileExists(atPath: self.pendingAudio.path)); return }
        audio.stop()
        self.recorder = nil
        do {
          try FileManager.default.moveItem(at: self.activeAudio, to: self.pendingAudio)
          try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
          result(true)
        } catch { result(FlutterError(code: "audio", message: error.localizedDescription, details: nil)) }
      case "pendingDictationPath":
        result(FileManager.default.fileExists(atPath: self.pendingAudio.path) ? self.pendingAudio.path : nil)
      case "discardDictation":
        do {
          if FileManager.default.fileExists(atPath: self.pendingAudio.path) { try FileManager.default.removeItem(at: self.pendingAudio) }
          result(nil)
        } catch { result(FlutterError(code: "audio", message: error.localizedDescription, details: nil)) }
      case "openUrl":
        guard let text = call.arguments as? String, let url = URL(string: text),
              ["http", "https"].contains(url.scheme?.lowercased() ?? "") else {
          result(FlutterError(code: "url", message: "Недопустимая ссылка", details: nil)); return
        }
        UIApplication.shared.open(url) { opened in
          if opened { result(nil) } else { result(FlutterError(code: "url", message: "Не удалось открыть ссылку", details: nil)) }
        }
      case "clipboardImage":
        if let data = UIPasteboard.general.image.flatMap(self.attachmentData) { result(FlutterStandardTypedData(bytes: data)) }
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
        var presenter = controller
        while let presented = presenter.presentedViewController {
          presenter = presented
        }
        presenter.present(picker, animated: true)
      default: result(FlutterMethodNotImplemented)
      }
    }
  }

  private func attachmentData(_ image: UIImage) -> Data? {
    let ratio = min(1, 2048 / max(image.size.width, image.size.height))
    let size = CGSize(width: image.size.width * ratio, height: image.size.height * ratio)
    let format = UIGraphicsImageRendererFormat()
    format.scale = 1
    return UIGraphicsImageRenderer(size: size, format: format).pngData { _ in
      image.draw(in: CGRect(origin: .zero, size: size))
    }
  }

  public func picker(_ picker: PHPickerViewController, didFinishPicking results: [PHPickerResult]) {
    picker.dismiss(animated: true)
    guard let result = imageResult else { return }
    imageResult = nil
    guard let provider = results.first?.itemProvider else { result(nil); return }
    guard provider.canLoadObject(ofClass: UIImage.self) else {
      result(FlutterError(code: "image", message: "Не удалось прочитать изображение", details: nil)); return
    }
    provider.loadObject(ofClass: UIImage.self) { object, error in
      let data = (object as? UIImage).flatMap(self.attachmentData)
      DispatchQueue.main.async {
        if let data = data { result(FlutterStandardTypedData(bytes: data)) }
        else { result(FlutterError(code: "image", message: error?.localizedDescription ?? "Не удалось прочитать изображение", details: nil)) }
      }
    }
  }
}
