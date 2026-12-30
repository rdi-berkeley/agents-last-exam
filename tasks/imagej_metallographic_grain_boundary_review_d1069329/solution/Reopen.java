import ij.IJ;
import ij.ImagePlus;
import ij.gui.Roi;
import ij.io.RoiDecoder;
import java.nio.file.Path;
import java.util.zip.ZipFile;

public class Reopen {
    public static void main(String[] args) throws Exception {
        for (String field : new String[]{"G01", "G02"}) {
            ImagePlus source = IJ.openImage(Path.of(args[0], field + "_field.png").toString());
            ImagePlus image = IJ.openImage(Path.of(args[1], field + "_overlay.tif").toString());
            if (source == null || image == null || image.getOverlay() == null) {
                throw new IllegalStateException("Native control did not reopen");
            }
            int count = 0;
            try (ZipFile archive = new ZipFile(Path.of(args[1], field + "_rois.zip").toFile())) {
                var entries = archive.entries();
                while (entries.hasMoreElements()) {
                    var entry = entries.nextElement();
                    if (!entry.getName().toLowerCase().endsWith(".roi")) continue;
                    Roi roi = new RoiDecoder(archive.getInputStream(entry).readAllBytes(), entry.getName()).getRoi();
                    if (roi == null || !roi.isArea()) throw new IllegalStateException("Invalid native control ROI");
                    count++;
                }
            }
            if (count != image.getOverlay().size()) throw new IllegalStateException("Control count mismatch");
            for (int index = 0; index < 65536; index++) {
                if (source.getProcessor().get(index) != image.getProcessor().get(index)) {
                    throw new IllegalStateException("Control RGB changed");
                }
            }
            System.out.println(field + " reopened in ImageJ " + IJ.getVersion() + ": " + count + " editable ROIs");
        }
    }
}
