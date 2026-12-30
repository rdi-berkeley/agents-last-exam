import ij.IJ;
import ij.ImagePlus;
import ij.gui.Roi;
import ij.io.RoiDecoder;
import ij.process.FloatPolygon;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.NoSuchFileException;
import java.nio.file.Path;
import java.nio.file.attribute.BasicFileAttributes;
import java.util.Base64;
import java.util.Locale;
import java.util.zip.ZipException;
import java.util.zip.ZipFile;

class NativeRead {
    private static String token(String text) {
        return Base64.getEncoder().encodeToString(text.getBytes(StandardCharsets.UTF_8));
    }

    private static void read(Path root, Path photos, String plate) throws IOException {
        ImagePlus image = IJ.openImage(photos.resolve(plate + ".jpg").toString());
        if (image == null) throw new IOException("Cannot open evaluator-owned photograph " + plate);
        Path path = root.resolve(plate + ".zip");
        try {
            if (!Files.readAttributes(path, BasicFileAttributes.class).isRegularFile()) {
                System.out.println("Issue\t" + plate + "\tnot a regular archive");
                return;
            }
        } catch (NoSuchFileException missing) {
            System.out.println("Missing\t" + plate);
            return;
        }
        try (ZipFile archive = new ZipFile(path.toFile())) {
            System.out.printf(Locale.ROOT, "Photo\t%s\t%d\t%d%n", plate, image.getWidth(), image.getHeight());
            var entries = archive.entries();
            while (entries.hasMoreElements()) {
                var entry = entries.nextElement();
                if (entry.isDirectory() || !entry.getName().endsWith(".roi")) continue;
                String name = token(entry.getName());
                byte[] bytes;
                try (var stream = archive.getInputStream(entry)) {
                    bytes = stream.readAllBytes();
                }
                Roi roi;
                try {
                    roi = new RoiDecoder(bytes, entry.getName()).getRoi();
                    if (roi == null) throw new IllegalArgumentException("null ROI");
                } catch (IOException | IllegalArgumentException | IndexOutOfBoundsException
                         | NegativeArraySizeException | NullPointerException malformed) {
                    System.out.println("Invalid\t" + plate + "\t" + name);
                    System.out.println("Issue\t" + plate + "\tinvalid ROI encoding");
                    continue;
                }
                FloatPolygon points = roi.getFloatPolygon();
                if (roi.getType() != Roi.POLYLINE || points == null || points.npoints != 3) {
                    System.out.println("Invalid\t" + plate + "\t" + name);
                    continue;
                }
                System.out.printf("Link\t%s\t%s", plate, name);
                for (int index = 0; index < 3; index++) {
                    System.out.printf(Locale.ROOT, "\t%.9g\t%.9g", points.xpoints[index], points.ypoints[index]);
                }
                System.out.println();
            }
        } catch (ZipException malformed) {
            System.out.println("Issue\t" + plate + "\tinvalid ZIP encoding");
        } finally {
            image.close();
        }
    }

    public static void main(String[] args) throws IOException {
        for (int index = 1; index <= 7; index++) {
            read(Path.of(args[0]), Path.of(args[1]), String.format(Locale.ROOT, "P%02d", index));
        }
    }
}
