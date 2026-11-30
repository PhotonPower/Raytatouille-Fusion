// Renders the app icon (resources/app/raytatouille-fusion.svg) into the files the platforms need:
//   build/<preset>/tools/make_app_icons <svg> <out dir>
// writes <out>/app.ico (16 … 256 px, PNG entries), <out>/AppIcon.iconset/ (for macOS iconutil)
// and <out>/png/<n>.png. tools/make_app_icons.sh runs it and copies the results into resources/.
#include <QBuffer>
#include <QDir>
#include <QFile>
#include <QGuiApplication>
#include <QImage>
#include <QPainter>
#include <QSvgRenderer>
#include <QtEndian>
#include <cstdio>

namespace {
QImage render(QSvgRenderer& svg, int size) {
  QImage image(size, size, QImage::Format_ARGB32_Premultiplied);
  image.fill(Qt::transparent);
  QPainter p(&image);
  p.setRenderHint(QPainter::Antialiasing);
  p.setRenderHint(QPainter::SmoothPixmapTransform);
  svg.render(&p, QRectF(0, 0, size, size));
  p.end();
  return image;
}

QByteArray png(const QImage& image) {
  QByteArray data;
  QBuffer buffer(&data);
  buffer.open(QIODevice::WriteOnly);
  image.save(&buffer, "PNG");
  return data;
}

template <typename T>
void put(QByteArray& out, T value) {
  const T le = qToLittleEndian(value);
  out.append(reinterpret_cast<const char*>(&le), sizeof(T));
}
}  // namespace

int main(int argc, char** argv) {
  QGuiApplication app(argc, argv);
  if (argc != 3) {
    std::fprintf(stderr, "usage: make_app_icons <svg> <out dir>\n");
    return 2;
  }
  QSvgRenderer svg(QString::fromLocal8Bit(argv[1]));
  if (!svg.isValid()) {
    std::fprintf(stderr, "cannot read %s\n", argv[1]);
    return 1;
  }
  const QDir out(QString::fromLocal8Bit(argv[2]));
  out.mkpath(QStringLiteral("png"));
  out.mkpath(QStringLiteral("AppIcon.iconset"));
  for (int n : {16, 24, 32, 48, 64, 128, 256, 512, 1024}) {
    render(svg, n).save(out.filePath(QStringLiteral("png/%1.png").arg(n)));
  }
  // macOS: icon_<n>x<n>[@2x].png
  for (int n : {16, 32, 128, 256, 512}) {
    render(svg, n).save(out.filePath(QStringLiteral("AppIcon.iconset/icon_%1x%1.png").arg(n)));
    render(svg, 2 * n).save(out.filePath(QStringLiteral("AppIcon.iconset/icon_%1x%1@2x.png").arg(n)));
  }
  // Windows: ICONDIR, one ICONDIRENTRY per size, then the PNG data (Vista and newer)
  const int sizes[] = {16, 20, 24, 32, 40, 48, 64, 128, 256};
  QList<QByteArray> images;
  for (int n : sizes) images << png(render(svg, n));
  QByteArray ico;
  put<quint16>(ico, 0);
  put<quint16>(ico, 1);
  put<quint16>(ico, static_cast<quint16>(images.size()));
  quint32 offset = 6 + 16 * static_cast<quint32>(images.size());
  for (qsizetype i = 0; i < images.size(); ++i) {
    const int n = sizes[i];
    ico.append(static_cast<char>(n >= 256 ? 0 : n));  // 0 = 256
    ico.append(static_cast<char>(n >= 256 ? 0 : n));
    ico.append('\0');  // no palette
    ico.append('\0');
    put<quint16>(ico, 1);   // planes
    put<quint16>(ico, 32);  // bits per pixel
    put<quint32>(ico, static_cast<quint32>(images[i].size()));
    put<quint32>(ico, offset);
    offset += static_cast<quint32>(images[i].size());
  }
  for (const QByteArray& d : images) ico.append(d);
  QFile f(out.filePath(QStringLiteral("app.ico")));
  if (!f.open(QIODevice::WriteOnly) || f.write(ico) != ico.size()) {
    std::fprintf(stderr, "cannot write app.ico\n");
    return 1;
  }
  return 0;
}
