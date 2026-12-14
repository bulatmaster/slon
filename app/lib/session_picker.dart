import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

class SessionPicker extends StatefulWidget {
  const SessionPicker({super.key, required this.windows, required this.recent, required this.onPreview});
  final List<Map<String, dynamic>> windows;
  final List<String> recent;
  final ValueChanged<String> onPreview;
  @override
  State<SessionPicker> createState() => _SessionPickerState();
}

class _SessionPickerState extends State<SessionPicker> {
  String query = '';
  int selected = 0;
  late final List<Map<String, dynamic>> ordered;
  final scroll = ScrollController();

  @override
  void initState() {
    super.initState();
    final ranks = {for (var i = 0; i < widget.recent.length; i++) widget.recent[i]: i};
    final indexed = widget.windows.indexed.toList()
      ..sort((a, b) {
        final order = (ranks[a.$2['id']] ?? 100000).compareTo(ranks[b.$2['id']] ?? 100000);
        return order != 0 ? order : a.$1.compareTo(b.$1);
      });
    ordered = indexed.map((entry) => entry.$2).toList();
  }

  @override
  void dispose() { scroll.dispose(); super.dispose(); }

  List<Map<String, dynamic>> filtered() {
    final terms = query.toLowerCase().split(RegExp(r'\s+')).where((s) => s.isNotEmpty);
    return ordered.where((row) {
      final text = '${row['title']} ${row['group']}'.toLowerCase();
      return terms.every(text.contains);
    }).toList();
  }

  @override
  Widget build(BuildContext context) {
    final rows = filtered();
    void choose() {
      final matches = filtered();
      if (matches.isNotEmpty) Navigator.pop(context, matches[selected.clamp(0, matches.length - 1)]['id']);
    }
    return Dialog(
      child: SizedBox(width: 650, child: Padding(
        padding: const EdgeInsets.all(20), child: Column(mainAxisSize: MainAxisSize.min, children: [
          Row(children: [const Expanded(child: Text('Поиск и последние вкладки', style: TextStyle(fontSize: 18, fontWeight: FontWeight.w600))),
            IconButton(tooltip: 'Закрыть (Esc)', onPressed: () => Navigator.pop(context), icon: const Icon(Icons.close))]),
          const SizedBox(height: 8),
          Focus(onKeyEvent: (_, event) {
            if (event is! KeyDownEvent && event is! KeyRepeatEvent) return KeyEventResult.ignored;
            if (event.logicalKey == LogicalKeyboardKey.arrowDown || event.logicalKey == LogicalKeyboardKey.arrowUp) {
              if (rows.isNotEmpty) {
                setState(() => selected = (selected + (event.logicalKey == LogicalKeyboardKey.arrowDown ? 1 : -1)).clamp(0, rows.length - 1));
                widget.onPreview(rows[selected]['id'] as String);
                if (scroll.hasClients) {
                  final top = selected * 56.0;
                  final position = scroll.position;
                  final offset = top < position.pixels ? top
                      : top + 56 > position.pixels + position.viewportDimension
                          ? top + 56 - position.viewportDimension : position.pixels;
                  scroll.jumpTo(offset.clamp(0.0, position.maxScrollExtent));
                }
              }
              return KeyEventResult.handled;
            }
            return KeyEventResult.ignored;
          }, child: TextField(autofocus: true, decoration: const InputDecoration(hintText: 'Название вкладки или проекта', prefixIcon: Icon(Icons.search)),
            onChanged: (value) {
              setState(() { query = value; selected = 0; });
              final matches = filtered();
              if (matches.isNotEmpty) widget.onPreview(matches.first['id'] as String);
            }, onSubmitted: (_) => choose())),
          const SizedBox(height: 12),
          Flexible(child: SizedBox(height: rows.isEmpty ? 80 : (rows.length.clamp(0, 5) * 56.0),
            child: rows.isEmpty ? const Center(child: Text('Совпадений нет')) : ListView.builder(
            controller: scroll, itemCount: rows.length, itemExtent: 56,
            itemBuilder: (_, index) { final row = rows[index]; return ListTile(
              selected: index == selected, selectedTileColor: const Color(0x308fbd89),
              title: Text('${row['title']}', maxLines: 1, overflow: TextOverflow.ellipsis),
              subtitle: Text('${row['group']}', maxLines: 1, overflow: TextOverflow.ellipsis),
              onTap: () => Navigator.pop(context, row['id']),
            ); },
          ))),
        ]),
      )),
    );
  }
}
