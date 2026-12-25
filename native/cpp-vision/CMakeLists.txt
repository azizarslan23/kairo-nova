cmake_minimum_required(VERSION 3.16)
project(kairo_cpp_vision LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

add_library(kairo_vision SHARED frame_diff.cpp)

if(MSVC)
    target_compile_options(kairo_vision PRIVATE /O2 /W4)
else()
    target_compile_options(kairo_vision PRIVATE -O3 -Wall -Wextra)
endif()
