# SLON changes to xterm 4.0.0

Upstream: https://github.com/TerminalStudio/xterm.dart, pub.dev xterm 4.0.0.
License retained in LICENSE. Only lib and package metadata are vendored.

- Forward mouse drag and release to mouse-aware terminal programs, with Shift
  reserved for terminal text selection.
- Correct wheel button codes to 64..67 (upstream added the Shift modifier bit).
- Disable the inner scrollable in alternate-screen mode so iOS bouncing physics
  cannot swallow touch drags intended for the outer terminal mouse-wheel handler.
- Update that scrollable when a running terminal switches buffers, and restore
  normal scrollback when it switches back.
- Expose a distinct entry point for scroll-generated arrow keys so SLON can
  forward them without treating scrolling as typing activity.
- Use clamped physics on the infinite scroll gesture surface.
- Reset the line offset when switching buffers/terminal instances.
- Reattach the correct callback when the infinite scroll position changes.
- Convert global pointer coordinates to local terminal coordinates for wheel events.

Regression: app/test/terminal_scroll_test.dart, reproduced on unmodified upstream.
