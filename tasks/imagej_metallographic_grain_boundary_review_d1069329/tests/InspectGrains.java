import ij.IJ;
import ij.ImagePlus;
import ij.gui.Roi;
import ij.io.Opener;
import ij.io.RoiDecoder;
import java.awt.Rectangle;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.Locale;
import java.util.zip.ZipException;
import java.util.zip.ZipFile;

public class InspectGrains {
    static class Area {
        String name;
        int[] pixels;
        Area(String name, int[] pixels) { this.name = name; this.pixels = pixels; }
    }

    static String quote(String text) {
        if (text == null) return "null";
        StringBuilder result = new StringBuilder("\"");
        for (char character : text.toCharArray()) {
            if (character == '"' || character == '\\') result.append('\\').append(character);
            else if (character < 32) result.append(String.format("\\u%04x", (int) character));
            else result.append(character);
        }
        return result.append('"').toString();
    }

    static Area area(Roi roi) {
        if (roi == null || !roi.isArea()) return null;
        Rectangle bounds = roi.getBounds();
        if (bounds.x < 0 || bounds.y < 0 || bounds.width <= 0 || bounds.height <= 0 ||
            (long) bounds.x + bounds.width > 256 || (long) bounds.y + bounds.height > 256) return null;
        var mask = roi.getMask();
        int[] pixels = new int[bounds.width * bounds.height];
        int count = 0;
        for (int row = 0; row < bounds.height; row++) {
            for (int column = 0; column < bounds.width; column++) {
                if (mask == null || mask.get(column, row) != 0) {
                    pixels[count++] = (row + bounds.y) * 256 + column + bounds.x;
                }
            }
        }
        if (count == 0) return null;
        return new Area(roi.getName(), Arrays.copyOf(pixels, count));
    }

    static String areas(List<Area> objects) {
        StringBuilder output = new StringBuilder("[");
        for (int index = 0; index < objects.size(); index++) {
            if (index > 0) output.append(',');
            Area object = objects.get(index);
            output.append("{\"name\":").append(quote(object.name));
            output.append(",\"pixels\":").append(Arrays.toString(object.pixels)).append('}');
        }
        return output.append(']').toString();
    }

    static boolean present(Path path) throws IOException {
        if (Files.notExists(path)) return false;
        var attributes = Files.readAttributes(path, java.nio.file.attribute.BasicFileAttributes.class);
        return attributes.isRegularFile();
    }

    public static void main(String[] args) throws Exception {
        Path sourcePath = Path.of(args[0]);
        Path archivePath = Path.of(args[1]);
        Path overlayPath = Path.of(args[2]);
        Files.readAllBytes(sourcePath);
        ImagePlus source = IJ.openImage(sourcePath.toString());
        if (source == null || source.getWidth() != 256 || source.getHeight() != 256 || source.getBitDepth() != 24) {
            throw new IllegalStateException("Evaluator source image cannot be opened as 256x256 RGB");
        }
        List<Area> objects = new ArrayList<>();
        List<Area> overlayObjects = new ArrayList<>();
        List<String> diagnostics = new ArrayList<>();
        boolean archiveComplete = present(archivePath);
        if (archiveComplete) {
            try (ZipFile archive = new ZipFile(archivePath.toFile())) {
                var entries = archive.entries();
                while (entries.hasMoreElements()) {
                    var entry = entries.nextElement();
                    if (entry.isDirectory() || !entry.getName().toLowerCase(Locale.ROOT).endsWith(".roi")) continue;
                    if (!entry.getName().endsWith(".roi")) {
                        archiveComplete = false;
                        diagnostics.add("ImageJ ROI Manager skips this entry: " + entry.getName());
                        continue;
                    }
                    byte[] bytes;
                    try (var stream = archive.getInputStream(entry)) { bytes = stream.readAllBytes(); }
                    try {
                        Area object = area(new RoiDecoder(bytes, entry.getName()).getRoi());
                        if (object == null) {
                            archiveComplete = false;
                            diagnostics.add("Invalid area ROI: " + entry.getName());
                        } else objects.add(object);
                    } catch (IOException | IllegalArgumentException | IndexOutOfBoundsException | NegativeArraySizeException exception) {
                        archiveComplete = false;
                        diagnostics.add("Invalid ROI encoding: " + entry.getName() + ": " + exception.getClass().getSimpleName());
                    }
                }
            } catch (ZipException exception) {
                archiveComplete = false;
                diagnostics.add("Invalid ZIP: " + exception.getMessage());
            }
        } else diagnostics.add("Missing ROI archive or not a regular file");

        boolean pixelsPreserved = false;
        boolean overlayComplete = false;
        if (present(overlayPath)) {
            ImagePlus image;
            try (var stream = Files.newInputStream(overlayPath)) {
                image = new Opener().openTiff(stream, overlayPath.getFileName().toString());
            } catch (IllegalArgumentException | IndexOutOfBoundsException | NegativeArraySizeException exception) {
                image = null;
                diagnostics.add("Invalid TIFF encoding: " + exception.getClass().getSimpleName());
            }
            if (image != null) {
                pixelsPreserved = image.getWidth() == 256 && image.getHeight() == 256 &&
                                  image.getBitDepth() == 24;
                if (pixelsPreserved) {
                    for (int index = 0; index < 65536; index++) {
                        if (image.getProcessor().get(index) != source.getProcessor().get(index)) {
                            pixelsPreserved = false;
                            break;
                        }
                    }
                }
                overlayComplete = image.getOverlay() != null;
                if (overlayComplete) {
                    for (Roi roi : image.getOverlay()) {
                        Area object = area(roi);
                        if (object == null) overlayComplete = false;
                        else overlayObjects.add(object);
                    }
                }
            } else diagnostics.add("TIFF cannot be reopened by ImageJ");
        } else diagnostics.add("Missing overlay TIFF or not a regular file");
        String report = "{\"imagej\":" + quote(IJ.getVersion()) +
            ",\"archive_complete\":" + archiveComplete + ",\"objects\":" + areas(objects) +
            ",\"pixels_preserved\":" + pixelsPreserved + ",\"overlay_complete\":" + overlayComplete +
            ",\"overlay_objects\":" + areas(overlayObjects) + ",\"diagnostics\":[" +
            String.join(",", diagnostics.stream().map(InspectGrains::quote).toList()) + "]}";
        Files.writeString(Path.of(args[3]), report);
    }
}
