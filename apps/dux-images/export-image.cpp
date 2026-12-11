#include <QCoreApplication>
#include <QDir>
#include <QFileInfo>
#include <QImageReader>
#include <QImageWriter>
#include <QTemporaryFile>
#include <cerrno>
#include <cstring>
#include <iostream>
#include <sys/stat.h>
#include <unistd.h>

static int fail(const QString &message) {
    std::cerr << message.toStdString() << std::endl;
    return 1;
}

int main(int argc, char **argv) {
    QCoreApplication app(argc, argv);
    const auto args = app.arguments();
    if (args.size() != 6)
        return fail("Expected destination, format, quality, width and height");
    const auto destination = args[1];
    const auto format = args[2].toLatin1();
    bool qualityOk, widthOk, heightOk;
    const int quality = args[3].toInt(&qualityOk);
    const int width = args[4].toInt(&widthOk);
    const int height = args[5].toInt(&heightOk);
    if (!QDir::isAbsolutePath(destination) || !QList<QByteArray>{"png", "jpeg", "webp", "tiff", "bmp"}.contains(format)
        || !qualityOk || quality < 0 || quality > 100 || !widthOk || !heightOk
        || width < 1 || height < 1 || width > 8192 || height > 8192 || qint64(width) * height * 4 > 128 * 1024 * 1024)
        return fail("Invalid export settings, or image exceeds the 128 MiB / graphics texture limit");
    struct stat status;
    const auto path = QFile::encodeName(destination);
    if (::lstat(path.constData(), &status) == 0)
        return fail("Export refuses to overwrite an existing file");
    if (errno != ENOENT)
        return fail(QString::fromLocal8Bit(std::strerror(errno)));

    QTemporaryFile render(QDir::tempPath() + "/dux-images-render-XXXXXX.png");
    if (!render.open())
        return fail("Could not create the temporary render file: " + render.errorString());
    render.close();
    std::cout << render.fileName().toStdString() << std::endl;
    std::string command;
    if (!std::getline(std::cin, command) || command != "save")
        return fail("Export render was cancelled or failed");

    QImageReader::setAllocationLimit(128);
    QImageReader reader(render.fileName(), "png");
    auto image = reader.read();
    if (image.isNull())
        return fail("Could not read the rendered image: " + reader.errorString());
    if (image.width() < width || image.height() < height)
        return fail("Rendered image has unexpected dimensions");
    image = image.copy(0, 0, width, height);
    // The shared shader has already flattened JPEG and BMP onto white.
    if (format == "jpeg" || format == "bmp")
        image = image.convertToFormat(QImage::Format_RGB32);
    image.setDevicePixelRatio(1);
    QTemporaryFile output(QFileInfo(destination).absolutePath() + "/.dux-images-XXXXXX");
    if (!output.open())
        return fail("Could not create the export file: " + output.errorString());
    QImageWriter writer(&output, format);
    if (format == "jpeg" || format == "webp")
        writer.setQuality(quality);
    if (!writer.write(image) || !output.flush())
        return fail("Could not encode the export: " + writer.errorString());
    // link() publishes the complete file atomically and never replaces an existing directory entry.
    if (::link(QFile::encodeName(output.fileName()).constData(), path.constData()) != 0)
        return fail(errno == EEXIST ? "Export refuses to overwrite an existing file" : QString::fromLocal8Bit(std::strerror(errno)));
    return 0;
}
