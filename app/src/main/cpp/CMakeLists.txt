cmake_minimum_required(VERSION 3.22)
project(lekhani CXX C)
# The speech engine: transcribe.cpp 0.6.0 (MIT), fetched by the builder into engine/
set(TRANSCRIBE_BUILD_TESTS OFF CACHE BOOL "")
set(TRANSCRIBE_BUILD_EXAMPLES OFF CACHE BOOL "")
set(TRANSCRIBE_BUILD_SHARED ON CACHE BOOL "")
set(TRANSCRIBE_GGML_BACKEND_DL ON CACHE BOOL "")
set(GGML_CPU_ALL_VARIANTS ON CACHE BOOL "")   # one library per kind of processor; the phone loads the best one it can run
set(TRANSCRIBE_INSTALL OFF CACHE BOOL "")
include_directories(${ENGINE}/include ${ENGINE}/src ${ENGINE}/src/third_party ${ENGINE})   # the engine looks for these from the top folder
add_subdirectory(${ENGINE} engine)
add_library(lekhani SHARED lekhani.cpp)
target_link_libraries(lekhani transcribe log)
