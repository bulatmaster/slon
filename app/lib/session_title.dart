import 'package:material_ui/material_ui.dart';

/// Render Claude's eight-spoked asterisk using the bundled terminal font.
/// System emoji fallback can turn even the text variant into a green tile.
class SessionTitle extends StatelessWidget {
  const SessionTitle(this.session, {super.key, this.style, this.maxLines = 1});

  final Map<String, dynamic>? session;
  final TextStyle? style;
  final int maxLines;

  @override
  Widget build(BuildContext context) {
    final title = Text(
      session?['title'] ?? 'SLON',
      style: style,
      maxLines: maxLines,
      overflow: TextOverflow.ellipsis,
    );
    if (session?['titleMarker'] != '✳') return title;
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        ExcludeSemantics(
          child: Text(
            '✳',
            style: TextStyle(
              fontFamily: 'DejaVu Sans Mono',
              fontWeight: FontWeight.bold,
              fontSize: (style?.fontSize ?? 14) * 1.45,
              height: 1,
              color: session?['sleeping'] == true
                  ? const Color(0x66e58b6a)
                  : const Color(0xffe58b6a),
            ),
          ),
        ),
        const SizedBox(width: 6),
        Flexible(child: title),
      ],
    );
  }
}
