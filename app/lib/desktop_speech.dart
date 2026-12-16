import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:material_ui/material_ui.dart';

import 'local_connection.dart';

Future<String> speechWorker(
  String root,
  List<String> args, [
  Map<String, String>? data,
]) async {
  final child = await Process.start('/usr/bin/python3', [
    '$root/server/speech.py',
    ...args,
  ]);
  final output = child.stdout.transform(utf8.decoder).join();
  final errors = child.stderr.transform(utf8.decoder).join();
  if (data != null) child.stdin.write(jsonEncode(data));
  await child.stdin.close();
  final status = await child.exitCode;
  if (status != 0) throw StateError((await errors).trim());
  return (await output).trim();
}

class SpeechSettings extends StatefulWidget {
  const SpeechSettings(this.root, {super.key});
  final String root;
  @override
  State<SpeechSettings> createState() => _SpeechSettingsState();
}

class _SpeechSettingsState extends State<SpeechSettings> {
  final token = TextEditingController();
  String mode = 'local', message = '';
  bool busy = true, model = false, hasKey = false;
  @override
  void initState() {
    super.initState();
    run('status');
  }

  @override
  void dispose() {
    token.dispose();
    super.dispose();
  }

  Future<void> run(String action) async {
    setState(() {
      busy = true;
      message = action == 'download' ? 'Загрузка модели…' : '';
    });
    try {
      final result = jsonDecode(
        await speechWorker(widget.root, [
          action,
        ], action == 'save' ? {'mode': mode, 'key': token.text} : null),
      );
      if (!mounted) return;
      model = result['model'];
      hasKey = result['hasKey'];
      if (action != 'download') mode = result['mode'];
      if (action == 'save') {
        token.clear();
        message = 'Сохранено';
      }
    } catch (e) {
      message = e is StateError
          ? e.message
          : 'Не удалось открыть настройки диктовки';
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  @override
  Widget build(BuildContext context) => Column(
    crossAxisAlignment: CrossAxisAlignment.start,
    children: [
      const Text('Диктовка', style: TextStyle(fontWeight: FontWeight.bold)),
      const Text('Для этого компьютера и подключённых телефонов'),
      DropdownButton<String>(
        value: mode,
        isExpanded: true,
        items: const [
          DropdownMenuItem(value: 'local', child: Text('Только на компьютере')),
          DropdownMenuItem(
            value: 'hybrid',
            child: Text('Groq с локальным резервом'),
          ),
          DropdownMenuItem(value: 'cloud', child: Text('Только Groq')),
        ],
        onChanged: busy
            ? null
            : (value) => setState(() {
                mode = value!;
                message = '';
              }),
      ),
      if (mode != 'local') ...[
        const Text(
          'Аудиозаписи отправляются в Groq. Ключ хранится на этом компьютере.',
        ),
        TextField(
          controller: token,
          enabled: !busy,
          obscureText: true,
          enableSuggestions: false,
          autocorrect: false,
          decoration: InputDecoration(
            labelText: hasKey
                ? 'Ключ сохранён. Введите новый для замены'
                : 'Ключ API Groq',
          ),
        ),
      ] else if (hasKey)
        const Text('При сохранении локального режима SLON забудет ключ.'),
      if (mode != 'cloud')
        model
            ? const Text('Модель Whisper установлена')
            : OutlinedButton(
                onPressed: busy ? null : () => run('download'),
                child: const Text('Скачать модель Whisper (~190 МБ)'),
              ),
      if (busy) const LinearProgressIndicator(),
      if (message.isNotEmpty) Text(message),
      FilledButton(
        onPressed: busy || (!model && mode != 'cloud')
            ? null
            : () => run('save'),
        child: const Text('Сохранить настройки диктовки'),
      ),
    ],
  );
}

class DesktopMic extends StatefulWidget {
  const DesktopMic(this.connection, this.notice, {super.key});
  final LocalConnection connection;
  final void Function(String) notice;
  @override
  State<DesktopMic> createState() => _DesktopMicState();
}

class _DesktopMicState extends State<DesktopMic> {
  Process? recorder;
  bool stopping = false;
  String? target;
  Timer? limit;
  @override
  void dispose() {
    limit?.cancel();
    recorder?.kill(ProcessSignal.sigkill);
    super.dispose();
  }

  void stop() {
    if (stopping || recorder == null) return;
    setState(() => stopping = true);
    recorder!.stdin.writeln('q');
    limit?.cancel();
    limit = Timer(
      const Duration(seconds: 5),
      () => recorder?.kill(ProcessSignal.sigkill),
    );
  }

  Future<void> record() async {
    final connection = widget.connection;
    final id = connection.current?['id'] as String?;
    if (id == null || target != null) return;
    setState(() => target = id);
    Directory? dir;
    try {
      dir = await Directory.systemTemp.createTemp('slon-mic-');
      if (!mounted) return;
      final file = '${dir.path}/recording.m4a';
      final child = await Process.start('ffmpeg', [
        '-v',
        'error',
        '-f',
        'pulse',
        '-i',
        'default',
        '-ac',
        '1',
        '-ar',
        '16000',
        '-c:a',
        'aac',
        '-t',
        '700',
        file,
      ]);
      if (!mounted) child.kill(ProcessSignal.sigkill);
      child.stdout.drain<void>();
      child.stderr.drain<void>();
      child.stdin.done.catchError((_) {});
      if (mounted) setState(() => recorder = child);
      final code = await child.exitCode;
      limit?.cancel();
      if (!mounted) return;
      setState(() => recorder = null);
      if (code != 0) {
        throw StateError(
          'Не удалось записать звук. Проверьте микрофон и PulseAudio.',
        );
      }
      final text = await speechWorker(connection.root, ['transcribe', file]);
      if (!mounted) return;
      if (connection.current?['id'] != id || !connection.controlling) {
        widget.notice('Вкладка сменилась. Диктовка не вставлена.');
        return;
      }
      await connection.pasteDictation('$text ', id);
    } catch (e) {
      if (mounted) {
        widget.notice(
          e is StateError ? e.message : 'Ошибка диктовки. Проверьте ffmpeg.',
        );
      }
    } finally {
      if (mounted) {
        setState(() {
          target = null;
          recorder = null;
          stopping = false;
        });
      }
      if (dir != null) await dir.delete(recursive: true);
    }
  }

  @override
  Widget build(BuildContext context) {
    final busy = target != null && (recorder == null || stopping);
    return IconButton(
      tooltip: busy
          ? 'Обработка записи'
          : recorder == null
          ? 'Начать диктовку'
          : 'Остановить и вставить',
      onPressed: busy
          ? null
          : recorder == null
          ? record
          : stop,
      icon: busy
          ? const SizedBox.square(
              dimension: 18,
              child: CircularProgressIndicator(strokeWidth: 2),
            )
          : recorder == null
          ? const Icon(Icons.mic_none)
          : const Icon(Icons.stop_circle, color: Colors.redAccent),
    );
  }
}
