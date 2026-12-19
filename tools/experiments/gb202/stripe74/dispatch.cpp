// CPU only. Link against a CUDA 13 host object without the CUDA runtime.
#include "neuro/fullk_cuda.cuh"
#include <cassert>
#include <cstdio>
#include <cstring>
#include <string>
namespace f = neuro::fullk;
static void *fat;
static const void *entries[16], *queried;
static const char *names[16];
static unsigned count, launched;
static dim3 grid, block;
static cudaKernel_t actual;
static std::int32_t *output;
extern "C" {
void **__cudaRegisterFatBinary(void *) { return &fat; }
void __cudaRegisterFatBinaryEnd(void **) {}
void __cudaUnregisterFatBinary(void **) {}
void __cudaRegisterFunction(void **, const char *ptr, char *, const char *name, int, uint3 *,uint3 *,dim3 *,dim3 *,int *) {
    assert(count < 16);
    entries[count] = ptr;
    names[count++] = name;
}
cudaError_t cudaGetLastError() { return cudaSuccess; }
cudaError_t cudaFuncGetAttributes(cudaFuncAttributes *, const void *p) {
    queried=p;
    return cudaSuccess;
}
cudaError_t cudaOccupancyMaxActiveBlocksPerMultiprocessor(int *, const void *p, int threads, size_t smem) {
    assert(p == queried && threads == 128 && !smem);
    return cudaSuccess;
}
unsigned __cudaPushCallConfiguration(dim3 g,dim3 b,size_t s,cudaStream_t t) {
    assert(!s && !t);
    grid=g;
    block=b;
    return 0;
}
cudaError_t __cudaPopCallConfiguration(dim3 *g,dim3 *b,size_t *s,void *t) {
    *g=grid;
    *b=block;
    *s=0;
    *static_cast<cudaStream_t*>(t)=nullptr;
    return cudaSuccess;
}
cudaError_t __cudaGetKernel(cudaKernel_t *h, const void *p) {
    *h=reinterpret_cast<cudaKernel_t>(const_cast<void *>(p));
    return cudaSuccess;
}
cudaError_t __cudaLaunchKernel(cudaKernel_t h,dim3 g,dim3 b,void **args,size_t s,cudaStream_t t) {
    assert(g.x == grid.x && g.y == grid.y && g.z == 1 && !s && !t);
    assert(b.x == 128 && b.y == 1 && b.z == 1);
    actual=h;
    output=*static_cast<std::int32_t**>(args[3]);
    ++launched;
    return cudaSuccess;
}
}
int main() {
    constexpr unsigned stripe = MODE ? 4 : 2;
    alignas(16) std::int8_t a[16],bt[16];
    std::int32_t val;
    std::uint32_t tr;
#if defined(NEURO_GB202GEO1) || defined(NEURO_STOREC42)
    f::PackedKernelResources res{};
    assert(f::packed_kernel_resources(res) == cudaSuccess);
    assert(queried && res.threads_per_cta == 128);
    assert(strstr(res.specialization, MODE ? "false, 4, true" : "false, 2, true"));
    puts(res.specialization);
#endif
    for(auto shape : {f::Shape{1536,5120},f::Shape{1536,6016},f::Shape{1024,8192},f::Shape{1536,5888}}) {
        for(bool keep : {false,true}) {
            auto *out = keep ? &val : nullptr;
            const auto prior=launched;
            const auto rc=f::launch_packed_fullk(a,bt,&tr,out,shape);
            if(!f::compact_panel(shape)) {
                assert(rc == cudaErrorInvalidValue && launched == prior);
                continue;
            }
            assert(rc == cudaSuccess && launched == prior+1 && output == out);
            assert(grid.x == (shape.cols/128)*stripe && grid.y == 12/stripe);
            unsigned i=0;
            while(i<count && entries[i]!=actual) ++i;
            assert(i<count);
            std::string pattern="fullk_kernel_laneILi128ELi128ELi1ELb0ELi"+std::to_string(stripe)+"ELb1ELb1E";
#ifdef NEURO_STOREC42
            pattern+=keep ? "Lb1E" : "Lb0E";
            assert((actual==queried)==!keep);
#elif defined(NEURO_GB202GEO1)
            assert(actual==queried);
#endif
            assert(strstr(names[i],pattern.c_str()));
            printf("S%u N=%d grid=%ux%u C=%d\n",stripe,shape.cols,grid.x,grid.y,int(keep));
        }
    }
#ifdef NEURO_GB202GEO1
    assert(launched==4);
#else
    assert(launched==2);
#endif
}
