/* Only for the PC tests on Windows: og_safety.c is POSIX, and this C library names two things differently. */
#include <io.h>
#define fsync _commit
