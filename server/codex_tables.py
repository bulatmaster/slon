"""Convert Markdown tables in a Codex clipboard copy, leaving other text intact."""
import re
import subprocess
import sys


def cells(line):
    row = line.strip()
    if '|' not in row:
        return []
    parts = re.split(r'(?<!\\)\|', row)
    if not parts[0]:
        parts.pop(0)
    if parts and not parts[-1]:
        parts.pop()
    return [part.strip().replace(r'\|', '|') for part in parts]


def plain_tables(text):
    lines = text.splitlines(keepends=True)
    output = []
    fence = None
    i = 0
    while i < len(lines):
        line = lines[i]
        marker = re.match(r'^ {0,3}(`{3,}|~{3,})', line)
        if marker or fence:
            if not fence:
                fence = marker[1]
            elif line.strip().startswith(fence) and not line.strip().strip(fence[0]):
                fence = None
        elif i + 2 < len(lines) and '|' in line and '|' in lines[i + 1]:
            headers = cells(line)
            rule = cells(lines[i + 1])
            if (len(headers) >= 2 and len(rule) == len(headers)
                    and all(headers) and all(re.fullmatch(':?-+:?', col) for col in rule)):
                key_value = (len(headers) == 2 and headers[0].casefold() in
                             ('показатель', 'параметр', 'критерий', 'поле', 'parameter', 'field'))
                rows = []
                end = i + 2
                while end < len(lines):
                    values = cells(lines[end])
                    if len(values) != len(headers):
                        break
                    ending = lines[end][len(lines[end].rstrip('\r\n')):]
                    fields = [f'{key}: {value}' for key, value in zip(headers, values) if value]
                    if not fields:
                        break
                    if key_value and all(values):
                        fields = [f'{values[0]}: {values[1]}']
                    elif values[0].casefold().rstrip(':') in ('итого', 'всего', 'total'):
                        fields[0] = values[0].rstrip(':')
                    rows.append('- ' + ', '.join(fields) + ending)
                    end += 1
                if rows:
                    output.extend(rows)
                    i = end
                    continue
        output.append(line)
        i += 1
    return ''.join(output)


def convert_copy(socket, name):
    tmux = ['tmux', '-S', socket]
    data = subprocess.check_output([*tmux, 'save-buffer', '-b', name, '-'])
    if b'|' not in data or b'\0' in data:
        return
    try:
        text = data.decode()
    except UnicodeDecodeError:
        return
    result = plain_tables(text)
    if result == text:
        return
    # Another copy may have arrived while the hook was running.
    latest = subprocess.check_output([*tmux, 'list-buffers', '-F', '#{buffer_name}']).splitlines()
    if latest[:1] == [name.encode()]:
        subprocess.run([*tmux, 'load-buffer', '-w', '-'],
                       input=result.encode(), check=True)


if __name__ == '__main__':
    convert_copy(*sys.argv[1:])
