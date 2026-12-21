// SPDX-License-Identifier: MIT
#define main original_main
#include "../../../../native/tests/compute_suspend_test.cpp"
#undef main

int main() {
    ResumeOnExit guard;
    lease_blocks_until_resume();
    hook_waits_for_the_open_lease();
    std::cout << "{\"schema\":\"context64.suspend_smoke.v1\",\"status\":\"PASS\","
                 "\"gpu_execution_observed\":false}\n";
}
