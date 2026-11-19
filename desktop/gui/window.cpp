#include <QApplication>
#include <QIcon>
#include <QMainWindow>
#include <QStandardPaths>
#include <QDir>
#include <QWebEngineView>
#include <QWebEngineProfile>
#include <QWebEngineSettings>
#include <QWebEngineFullScreenRequest>

int main(int argc,char **argv) {
    QApplication app(argc,argv);
    app.setApplicationName("agent-terminal-gui");
    app.setDesktopFileName("agent-terminal-gui");
    QMainWindow window;
    window.setWindowIcon(QIcon::fromTheme("utilities-terminal"));
    window.resize(1400,950);
    auto profile=new QWebEngineProfile("agent-terminal", &window);
    profile->setCachePath(QDir::homePath()+"/.cache/agent-terminal/gui/web");
    profile->setPersistentStoragePath(QDir::homePath()+"/.local/state/agent-terminal/gui/web");
    auto view=new QWebEngineView(&window);
    auto page=new QWebEnginePage(profile,view);
    view->setPage(page);
    view->setContextMenuPolicy(Qt::NoContextMenu);
    page->settings()->setAttribute(QWebEngineSettings::JavascriptCanAccessClipboard,true);
    page->settings()->setAttribute(QWebEngineSettings::JavascriptCanPaste,true);
    page->settings()->setAttribute(QWebEngineSettings::FullScreenSupportEnabled,true);
    page->setBackgroundColor(QColor("#232629"));
    QObject::connect(view,&QWebEngineView::titleChanged,&window,&QMainWindow::setWindowTitle);
    QObject::connect(page,&QWebEnginePage::fullScreenRequested,&window,[&](QWebEngineFullScreenRequest request){request.accept();if(request.toggleOn())window.showFullScreen();else window.showNormal();});
    window.setCentralWidget(view);
    view->load(QUrl("http://127.0.0.1:9079/?session=projects"));
    window.show();
    return app.exec();
}
