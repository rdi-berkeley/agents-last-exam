import ij.IJ;
import ij.gui.PointRoi;
import ij.gui.Roi;
import ij.io.RoiDecoder;
import ij.process.FloatPolygon;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;

class NativePoints {
    public static void main(String[] args) throws IOException {
        System.out.println("IMAGEJ\t" + IJ.getVersion());
        for (String filename : args) {
            Path path = Path.of(filename);
            byte[] content = Files.readAllBytes(path);
            FloatPolygon polygon;
            try {
                Roi roi = new RoiDecoder(content, path.getFileName().toString()).getRoi();
                if (!(roi instanceof PointRoi points)) {
                    System.out.println(path.getFileName() + "\tNOT_POINT");
                    continue;
                }
                polygon = points.getFloatPolygon();
            } catch (IOException | RuntimeException malformed) {
                System.out.println(path.getFileName() + "\tINVALID");
                continue;
            }
            System.out.print(path.getFileName() + "\tPOINT");
            for (int index = 0; index < polygon.npoints; index++) {
                System.out.print("\t" + Double.toString((double) polygon.xpoints[index])
                    + "," + Double.toString((double) polygon.ypoints[index]));
            }
            System.out.println();
        }
    }
}
