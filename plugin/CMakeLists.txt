cmake_minimum_required(VERSION 3.24)
project(texswap LANGUAGES CXX)

if(NOT WIN32 OR NOT CMAKE_SIZEOF_VOID_P EQUAL 8)
    message(FATAL_ERROR "Build this on Windows for x64.")
endif()

# VISE SDK headers (vise.h / vise.hpp, MIT) are in third_party/vise.
add_library(texswap MODULE src/texswap.cpp)
target_include_directories(texswap PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/third_party/vise")
target_compile_features(texswap PRIVATE cxx_std_20)
target_compile_definitions(texswap PRIVATE WIN32_LEAN_AND_MEAN NOMINMAX)
target_compile_options(texswap PRIVATE /W4 /permissive- /utf-8 /EHsc)
set_property(TARGET texswap PROPERTY MSVC_RUNTIME_LIBRARY "MultiThreaded$<$<CONFIG:Debug>:Debug>")
set_target_properties(texswap PROPERTIES PREFIX "" OUTPUT_NAME "texswap" SUFFIX ".asi")
