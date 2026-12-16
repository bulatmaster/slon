import 'dart:async';
import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';

const vteChannel = MethodChannel('slon/desktop');

/// The PTY may split an OSC 52 write anywhere. Never answer clipboard queries.
class ClipboardWrites {
  final void Function(String) write;
  ClipboardWrites(this.write);
  final _payload = StringBuffer();
  static const _prefix = '\x1b]52;';
  int _matched = 0;
  bool _escape = false;

  void add(List<int> chunk) {
    if (_matched == 0 && !chunk.contains(27)) return;
    for (final c in chunk) {
      if (_matched < _prefix.length) {
        _matched = c == _prefix.codeUnitAt(_matched)
            ? _matched + 1
            : c == 27
            ? 1
            : 0;
        continue;
      }
      if (c == 7 || (_escape && c == 92)) {
        final data = _payload.toString();
        final sep = data.indexOf(';');
        if (sep >= 0 && data.substring(sep + 1) != '?') {
          try {
            write(utf8.decode(base64.decode(data.substring(sep + 1))));
          } on FormatException {
            // Invalid clipboard data is never forwarded.
          }
        }
        reset();
      } else if (_escape || _payload.length > 1400000) {
        reset();
      } else if (c == 27) {
        _escape = true;
      } else {
        _payload.writeCharCode(c);
      }
    }
  }

  void reset() {
    _matched = 0;
    _escape = false;
    _payload.clear();
  }
}

/// Reserve the terminal's rectangle in Flutter. GTK owns all terminal input
/// and rendering. Dialogs get a passive preview so they can cover the surface.
class VteSurface extends StatefulWidget {
  const VteSurface({super.key, required this.active, required this.fontSize});
  final bool active;
  final double fontSize;

  @override
  State<VteSurface> createState() => _VteSurfaceState();
}

class _VteSurfaceState extends State<VteSurface> {
  List<int>? _last;
  Uint8List? _preview;
  Timer? _timer;
  bool _pending = false;

  Future<void> _capture() async {
    if (_pending) return;
    _pending = true;
    try {
      final image = await vteChannel.invokeMethod<Uint8List>('vteSnapshot');
      if (mounted && _timer != null && image != null) {
        setState(() => _preview = image);
      }
    } finally {
      _pending = false;
    }
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final covered = ModalRoute.isCurrentOf(context) == false;
    return LayoutBuilder(
      builder: (context, constraints) {
        WidgetsBinding.instance.addPostFrameCallback((_) async {
          if (!mounted || !context.mounted) return;
          final box = context.findRenderObject() as RenderBox;
          final origin = box.localToGlobal(Offset.zero);
          final layout = [
            origin.dx.round(),
            origin.dy.round(),
            box.size.width.round(),
            box.size.height.round(),
            widget.fontSize.round(),
            widget.active ? 1 : 0,
            covered ? 1 : 0,
          ];
          if (listEquals(layout, _last)) return;
          _last = layout;

          _timer?.cancel();
          _timer = null;
          _preview = null;
          final needsPreview = await vteChannel.invokeMethod<bool>(
            'vteLayout',
            layout,
          );
          if (!mounted || !identical(layout, _last)) return;
          if (widget.active && covered && needsPreview == true) {
            _timer = Timer.periodic(
              const Duration(milliseconds: 125),
              (_) => _capture(),
            );
            unawaited(_capture());
          }
        });
        return covered && widget.active && _preview != null
            ? Image.memory(_preview!, gaplessPlayback: true, fit: BoxFit.fill)
            : const SizedBox.expand();
      },
    );
  }
}
