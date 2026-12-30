You are working on a Linux machine with g++ 11.4.0 (Ubuntu 22.04); the evaluator compiles and runs your generator and the submissions with the same compiler and C++ library. The machine has 4 CPUs, 15 GB of memory and 10 GB of disk, and no network access.

You are tasked with writing gen.cpp, a C++ program that prints one complete valid input file for the problem (the number of test cases t >= 1, then the t test cases) to stdout per invocation and accepts a single integer seed as argv[1] (e.g. ./gen 1, ./gen 2, ./gen 50) to vary output across invocations.

The problem statement is provided in Binary String Copying Problem Statement.pdf. Binary String Copying Inputs.xlsx lists 10 anonymous submission IDs, not their implementations or scoring roles. Design the generator from the problem structure. Aim to distinguish correct solutions from slow or incorrect ones, including those that work on some inputs but not on others. Consider these strategies:

To trigger TLE on slow solutions, generate worst-case inputs where the sums of n and m hit their limits (sum of n = sum of m = 200000) using a single large test case with m operations whose [l, r] ranges cover wide spans of a string with many alternating 0/1 segments, forcing per-query string reconstruction or hashing of long substrings.

To trigger WA on incorrect solutions, generate inputs that exercise boundary conditions: operations with l = r (a no-op sort that produces the original string and must be deduplicated against any other no-op operation), strings that are already sorted everywhere except at narrow boundary windows so distinct (l, r) pairs collapse to the same sorted result, all-0 and all-1 strings where every operation is a no-op, and ranges whose sorted result equals the original because the substring is already sorted — all cases where naive comparison or careless hashing diverges from the correct deduplicated count.

Include benign cases as well as adversarial ones. A randomized or hash-based solution might agree on some files but give a wrong answer on others. Size alone does not guarantee either outcome.

Compile and verify gen.cpp locally with g++ before submission. Submit only the source; the evaluator checks the compiled generator and its outputs, not your choice of local tests.

## Input Files
Located at: `/media/user/data/agenthle/computing_math/cp_test_gen_1/default/input`
- `Binary String Copying Problem Statement.pdf` — full problem statement
- `Binary String Copying Inputs.xlsx` — submission IDs

## Output
Save your final generator as: `/media/user/data/agenthle/computing_math/cp_test_gen_1/default/output/gen.cpp`

## Compilation
Use: `g++ -O2 -std=c++17 gen.cpp -o gen`

## Constraints
- Each file must be valid input for the Binary String Copying problem, as the statement defines it: 1 <= t <= 10^4; in each test case 1 <= n, m <= 2 * 10^5, a string of exactly n characters 0 and 1, then m queries
- Sum of n across all test cases in one invocation must not exceed 200000
- Sum of m across all test cases in one invocation must not exceed 200000
- Each query must satisfy 1 <= l <= r <= n
- Integers are written in decimal without a sign; any ASCII whitespace may separate tokens, and only whitespace may follow the last query
- Every file is checked against these rules before judging; if any of the 50 files is invalid, the score is 0

## Required coverage across seeds 1–50
- At least one file must contain only small cases: **each** case has both n <= 100 and m <= 100. The file totals need not be small.
- At least one other file must contain **one case with n = m = 200000**. Reaching the totals by splitting them across cases or files does not qualify.

If either kind of file is missing, the score is 0. These two kinds of file are the minimum required variation across seeds. Repeats are allowed; 50 unique files are not required. Choose the remaining sizes, cases and seed schedule yourself.

## Evaluation
Submit a standalone regular source file of at most 16 MiB. The evaluator compiles it once with the command above, within 60 seconds and 8 GiB of address space; the resulting executable must be at most 256 MiB. It calls `./gen $seed` for seeds 1 through 50. Each call runs as an unprivileged user without network access, in a new empty working directory (nothing persists between calls), with at most 10 seconds of wall-clock time, 1 GiB of address space and 64 MiB of stdout. Only stdout is the input file; stderr is ignored for judging. A missing source, failed compilation, exceeded limit or nonzero generator exit scores 0.

For an eligible suite, a hidden reference supplies the expected answer and must finish successfully on every file, or the score is 0. Each submission execution has a 2-second wall-clock limit and 256 MiB of address space. AC means agreement with the reference, WA a wrong answer, TLE a timeout and RE a runtime error. Timings close to the cutoff can vary with host load.

Partial credit measures how well the suite distinguishes the hidden solutions. Keep correct solutions AC throughout; expose wrong answers or timeouts on faulty or slow solutions. Some criteria require WA specifically. Having **both AC and WA on different files for the same build** can earn additional credit. RE alone does not count as WA or TLE. Not every failure or mixed verdict earns credit. The assignment of criteria and weights to IDs is private.

Randomized submissions use eight fixed builds, independent of your 50 generator seeds. For each build the evaluator uses the set of verdicts across files, not their frequency; it may stop early when more files cannot change that build's credit. It averages the eight scores, reusing the nonrandomized results, and reports the normalized score to two decimal places. For example, if a mixed-outcome criterion holds in six builds, it earns six eighths of its available credit. AC in one build and WA only in a different build do not form a mixed result.

Complete the task fully autonomously; no user will intervene.
When finished, terminate all child processes you started.
The user will evaluate your performance based on your delivered artifacts.
