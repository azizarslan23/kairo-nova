// K.A.I.R.O. C++20 Vision Kernel
// Fast grayscale buffer delta calculator exported with a clean C ABI for Python ctypes / Rust FFI.

#include <cstdint>
#include <cstdlib>

#ifdef _WIN32
  #define KAIRO_EXPORT __declspec(dllexport)
#else
  #define KAIRO_EXPORT __attribute__((visibility("default")))
#endif

extern "C" {

KAIRO_EXPORT double kairo_frame_diff_pct(
    const uint8_t* prev_gray,
    const uint8_t* curr_gray,
    size_t len,
    uint8_t threshold
) {
    if (!prev_gray || !curr_gray || len == 0) {
        return 100.0;
    }
    size_t changed = 0;
    for (size_t i = 0; i < len; ++i) {
        int diff = static_cast<int>(curr_gray[i]) - static_cast<int>(prev_gray[i]);
        if (diff < 0) diff = -diff;
        if (diff > static_cast<int>(threshold)) {
            ++changed;
        }
    }
    return (static_cast<double>(changed) * 100.0) / static_cast<double>(len);
}

}  // extern "C"
