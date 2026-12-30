#include <cstdint>
#include <fstream>
#include <iostream>
#include <string>
#include <vector>

int main(int argc, char** argv) {
    if (argc != 7) return 2;
    const int depth = std::stoi(argv[1]);
    const int height = std::stoi(argv[2]);
    const int width = std::stoi(argv[3]);
    const int plane = height * width;
    const int total = depth * plane;
    if (depth < 1 || height < 1 || width < 1 || total > 64000000) return 3;
    std::vector<uint8_t> lumen(total), seeds(total);
    std::ifstream lumen_file(argv[4], std::ios::binary);
    std::ifstream seeds_file(argv[5], std::ios::binary);
    if (!lumen_file.read(reinterpret_cast<char*>(lumen.data()), total)) return 4;
    if (!seeds_file.read(reinterpret_cast<char*>(seeds.data()), total)) return 5;
    std::vector<int32_t> distance(total, -2);
    std::vector<int32_t> queue;
    queue.reserve(total);
    for (int index = 0; index < total; ++index) {
        if (lumen[index]) distance[index] = -1;
        if (seeds[index]) {
            if (!lumen[index]) return 6;
            distance[index] = 0;
            queue.push_back(index);
        }
    }
    for (size_t head = 0; head < queue.size(); ++head) {
        const int index = queue[head];
        const int column = index % width;
        const int row = (index / width) % height;
        const int section = index / plane;
        auto visit = [&](int neighbor) {
            if (distance[neighbor] == -1) {
                distance[neighbor] = distance[index] + 2;
                queue.push_back(neighbor);
            }
        };
        if (column > 0) visit(index - 1);
        if (column + 1 < width) visit(index + 1);
        if (row > 0) visit(index - width);
        if (row + 1 < height) visit(index + width);
        if (section > 0) visit(index - plane);
        if (section + 1 < depth) visit(index + plane);
    }
    std::ofstream output(argv[6], std::ios::binary);
    output.write(reinterpret_cast<char*>(distance.data()), total * sizeof(int32_t));
    return output ? 0 : 7;
}
