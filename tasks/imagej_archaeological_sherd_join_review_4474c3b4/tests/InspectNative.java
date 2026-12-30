import ij.IJ;
import ij.ImagePlus;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;

public class InspectNative {
    public static void main(String[] args) throws Exception {
        ImagePlus probe = IJ.openImage(args[1]);
        if (probe == null) throw new IllegalStateException("ImageJ failed its trusted input probe");
        probe.close();
        for (int index = 2; index < args.length; index++) {
                String name = args[index];
                Path path = Path.of(args[0], name);
                if (!Files.isRegularFile(path)) continue;
                ImagePlus image = IJ.openImage(path.toString());
                if (image == null) {
                    System.out.println("ALE_NATIVE\t" + name + "\tunreadable");
                    continue;
                }
                ArrayList<String> labels = new ArrayList<>();
                for (int slice = 1; slice <= image.getStackSize(); slice++) {
                    labels.add(String.valueOf(image.getStack().getSliceLabel(slice)));
                }
                System.out.println("ALE_NATIVE\t" + name + "\t" + image.getBitDepth() + "\t"
                    + image.getWidth() + "\t" + image.getHeight() + "\t" + image.getStackSize()
                    + "\t" + String.join(",", labels));
                image.close();
        }
    }
}
