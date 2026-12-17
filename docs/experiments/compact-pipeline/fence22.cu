#include <cuda.h>
#include <chrono>
#include "fullk_kernel.cu"
#include <vector>
#include <stdio.h>
#include <stdlib.h>
#include <algorithm>

#include "noise_fuse.cu"
#include "jackpot.cu"
namespace neuro::fullk{ namespace {
__device__ __forceinline__ void load22(std::uint32_t* r, std::uint32_t address) {
    asm volatile("ldmatrix.sync.aligned.m8n8.x4.shared.b16 {%0, %1, %2, %3}, [%4];\n"
                 : "=r"(r[0]), "=r"(r[1]), "=r"(r[2]), "=r"(r[3])
                 : "r"(address) : "memory");
}
template<int Stage, int Rows = 128, int Cols = 128, int Group = 1, bool Tree = true,
         int Stripe = 1, bool Packed = false>
__global__ __launch_bounds__(Rows * Cols / 128, Packed ? 3 : 1)
void step22(const std::int8_t* a, const std::int8_t* bt,
                       std::uint32_t* transcript, std::int32_t* final_c, Shape shape) {
#if defined(__CUDA_ARCH__) && __CUDA_ARCH__ >= 800
    static_assert(Rows > 0 && Cols > 0 && Rows % 64 == 0 && Cols % 64 == 0);
    static_assert(Rows + Cols <= 384 && Rows * Cols <= 32768);
    static_assert(Group == 1 || Group == 2);
    static_assert(inner == 4096 && rank == 128 && milestones == 32);
    static_assert(hash_rows == 8 && hash_cols == 16);
    constexpr int panel = (Rows + Cols) * 64;
    __shared__ __align__(512) std::int8_t smem[2 * panel];
    const unsigned base = static_cast<unsigned>(__cvta_generic_to_shared(smem));
    const int tid = static_cast<int>(threadIdx.x);
    const int lane = tid & 31, warp = tid >> 5;
    // A group of Stripe consecutive CTAs shares a Bt panel. A 1024-row
    // stripe bounds the working set of A even on the tallest fields.
    static_assert(Stripe == 1 || Stripe == 8 || (Packed && Stripe == 2));
    static_assert(!Packed || (Rows == 128 && Cols == 128 && Stripe == 2));
    const int cta_m = (blockIdx.y * Stripe + blockIdx.x % Stripe) * Rows;
    const int cta_n = (blockIdx.x / Stripe) * Cols;

    // The row parity chooses banks 0..15 vs 16..31. Bits 1 and 2 of
    // the row permute its four 16-byte vectors for conflict-free ldmatrix.
    const int copy_row = tid >> 2;
    const int k16 = (tid & 3) * 16;
    const unsigned dst = base + copy_row * 64 + (k16 ^ (((copy_row >> 1) & 3) * 16));
    const auto* src_a = a + cta_m * inner + (Packed ? 0 : k16);
    const auto* src_b = bt + cta_n * inner + (Packed ? 0 : k16);
#if __CUDA_ARCH__ >= 900
    __shared__ __align__(16) unsigned long long bar[2];
    const unsigned bars = static_cast<unsigned>(__cvta_generic_to_shared(bar));
    if constexpr (Packed) {
        if (tid == 0) {
            asm volatile("mbarrier.init.shared::cta.b64 [%0], 1;" :: "r"(bars) : "memory");
            asm volatile("mbarrier.init.shared::cta.b64 [%0], 1;" :: "r"(bars + 8) : "memory");
            asm volatile("fence.proxy.async.shared::cta;" ::: "memory");
            lanek_bulk(bars, base, src_a, src_b, 0);
            lanek_bulk(bars + 8, base + panel, src_a, src_b, 64);
        }
        __syncthreads();
    } else
#else
    if constexpr (Packed) {
        asm volatile("trap;");
        return;
    } else
#endif
    {
        lanek_stage<Rows, Cols>(dst, src_a, src_b, copy_row);
    }

    const int wm = (warp / (Cols / 64)) * 64;
    const int wn = (warp % (Cols / 64)) * 64;
    const int phase = ((lane >> 1) & 3) * 16;
    const int ar = wm + (lane & 15);
    const int br = Rows + wn + (lane & 7) + ((lane >> 4) * 8);
    const int ao = ar * 64 + (phase ^ ((lane >> 4) * 16));
    const int bo = br * 64 + (phase ^ (((lane >> 3) & 1) * 16));

    const int row0 = cta_m + wm + (lane >> 2) * hash_rows;
    const int col0 = cta_n + wn + (lane & 3) * hash_cols;
    const int tile_cols = shape.cols / hash_cols;
    const int tiles = (shape.rows / hash_rows) * tile_cols;
    auto* out = transcript + (row0 / hash_rows) * tile_cols + col0 / hash_cols;
    std::int32_t d[32][4] = {};

    #pragma unroll 1
    for (int m = 0; m < milestones; ++m) {
        #pragma unroll
        for (int half_k = 0; half_k < 2; ++half_k) {
            // Each buffer has its own barrier, advancing once per milestone.
            // Retire all reads of the opposite panel before overwriting it.
            const int next_k = m * rank + (half_k + 1) * 64;
            const bool more = half_k == 0 || m + 1 < milestones;
#if __CUDA_ARCH__ >= 900
            if constexpr (Packed) {
                lanek_wait(bars + half_k * 8, m & 1);
            } else
#endif
            {
                asm volatile("cp.async.wait_group 0;\n" ::: "memory");
                __syncthreads();
                if (more)
                    lanek_stage<Rows, Cols>(dst + (1 - half_k) * panel,
                                            src_a + next_k, src_b + next_k, copy_row);
            }
            const unsigned cur = base + half_k * panel;
            #pragma unroll
            for (int first = 0; first < 2; first += Group) {
                std::uint32_t af[Group][4][4], bf[Group][4][4];
                #pragma unroll
                for (int s = 0; s < Group; ++s) {
                    const int k = (first + s) * 32;
                    const unsigned ap = cur + (ao ^ k);
                    const unsigned bp = cur + (bo ^ k);
                    #pragma unroll
                    for (int i = 0; i < 4; ++i) {
                        load22(af[s][i], ap + i * 16 * 64);
                        load22(bf[s][i], bp + i * 16 * 64);
                    }
                }
                #pragma unroll
                for (int s = 0; s < Group; ++s) {
                    #pragma unroll
                    for (int j = 0; j < 8; ++j) {
                        #if __CUDA_ARCH__ >= 900
                        if (first == 1 && j == Stage && m + 1 < milestones) {
                            asm volatile("fence.proxy.async.shared::cta;" ::: "memory");
                            __syncthreads();
                            if (tid == 0) {
                                asm volatile("fence.proxy.async.shared::cta;" ::: "memory");
                                lanek_bulk(bars + half_k * 8, cur, src_a, src_b,
                                                 (m+1)*128+half_k*64);
                            }
                            __syncwarp();
                        }
                        #endif
                        const int pos = 2 * (j & 1);
                        const std::uint32_t b[2] = {bf[s][j >> 1][pos], bf[s][j >> 1][pos + 1]};
                        #pragma unroll
                        for (int i = 0; i < 4; ++i)
                            mma_16832(d[8 * i + j], af[s][i], b);
                    }
                }
            }
        }
        out[m * tiles] = lanek_hash<Tree>(d);
    }

    // Undo both permutations using D's register layout. Each M16 gives
    // two logical rows, each N8 a pair of adjacent logical columns.
    if (final_c) {
        #pragma unroll
        for (int i = 0; i < 4; ++i) {
            #pragma unroll
            for (int j = 0; j < 8; ++j) {
                #pragma unroll
                for (int r = 0; r < 4; ++r) {
                    final_c[(row0 + 2 * i + (r >> 1)) * shape.cols + col0 + 2 * j + (r & 1)] =
                        d[8 * i + j][r];
                }
            }
        }
    }
#else
    asm volatile("trap;");
#endif
}

}

#define CK(x) do{auto e=(x);if(e!=cudaSuccess){printf("Error %d %d %s\n",__LINE__,int(e),cudaGetErrorString(e));exit(2);}}while(0)
void test(){
 cudaDeviceProp prop; CK(cudaGetDeviceProperties(&prop,0));
 printf("GPU %d %d %d\n",prop.major,prop.minor,prop.multiProcessorCount);
 unsigned *h;int8_t* a,*b;
 constexpr int rows=1536,cols=5120;
 constexpr size_t macs=32212254720ull;
 Shape shape{rows,cols};
 CK(cudaMalloc(&a,rows*4096));CK(cudaMalloc(&b,cols*4096));CK(cudaMalloc(&h,rows*cols));
 unsigned r=131; std::vector<int8_t> v((rows+cols)*4096);
 for(auto &x:v){r=r*1664525u+1013904223u;int y=r>>26;r=r*1664525u+1013904223u;x=y-int(r>>26);}
 CK(cudaMemcpy(a,v.data(),rows*4096,cudaMemcpyHostToDevice));CK(cudaMemcpy(b,v.data()+rows*4096,cols*4096,cudaMemcpyHostToDevice));
 cudaEvent_t st,en;CK(cudaEventCreate(&st)); CK(cudaEventCreate(&en));
 std::vector<uint32_t> reference(rows*cols/4),candidate(reference.size());
 int8_t *pa,*pb;
 auto prepare=[&](int8_t **ptr,int count,bool isA){
  std::vector<std::int8_t> buf(count*4096);
  for(int p=0;p<count;p++){
   int logical= isA ? ((p & ~63) | ((p & 7) << 3) | ((p >> 3) & 7)) : ((p & ~63) | ((p & 6) << 3) | ((p >> 2) & 14) | (p & 1));
   for(int k=0;k<4096;k+=64) for(int x=0;x<64;x+=16)
     std::copy_n(&v[(logical+(isA?0:rows))*4096+k+x],16,&buf[(p&~127)*4096+k*128+(p&127)*64+(x^(((p>>1)&3)*16))]);
  }
  CK(cudaMalloc(ptr,buf.size()));CK(cudaMemcpy(*ptr,buf.data(),buf.size(),cudaMemcpyHostToDevice));
 };
 prepare(&pa,rows,true);prepare(&pb,cols,false);
 fullk_kernel_lane<128,128,2,false><<<dim3(40,12),128>>>(a,b,h,nullptr,shape);
 CK(cudaMemcpy(reference.data(),h,rows*cols,cudaMemcpyDeviceToHost));
 auto one=[&](int sel,int j){switch(sel){
 case 0: fullk_kernel_lane<128,128,1,false,2,true><<<dim3(80,6),128>>>(pa,pb,h,nullptr,shape);break;
 case 1: step22<0,128,128,1,false,2,true><<<dim3(80,6),128>>>(pa,pb,h,nullptr,shape);break;
 case 2: step22<4,128,128,1,false,2,true><<<dim3(80,6),128>>>(pa,pb,h,nullptr,shape);break;
 case 3: step22<7,128,128,1,false,2,true><<<dim3(80,6),128>>>(pa,pb,h,nullptr,shape);break;
 }};
 int errs=0;
 for(int rep=0;rep<16;rep++)for(int sel=0;sel<4;sel++){CK(cudaMemset(h,0,rows*cols));one(sel,0);CK(cudaMemcpy(candidate.data(),h,rows*cols,cudaMemcpyDeviceToHost));
 if(candidate!=reference){size_t idx=0;int count=0;for(size_t z=0;z<reference.size();z++)if(candidate[z]!=reference[z]){if(!count)idx=z;count++;}
 printf("diff rep%d mode%d offset%llu words%d\n",rep,sel,(unsigned long long)idx,count);errs++;}}
 if(errs)exit(9);
 printf("matched 1966080 words\n");
 auto info=[](int mode,auto func){cudaFuncAttributes a{};CK(cudaFuncGetAttributes(&a,func));int n=0;
 CK(cudaOccupancyMaxActiveBlocksPerMultiprocessor(&n,func,128,0));
 printf("mode %d regs %d blocks %d shared %zu local %zu\n",mode,a.numRegs,n,a.sharedSizeBytes,a.localSizeBytes);};
 info(0,fullk_kernel_lane<128,128,1,false,2,true>);
 info(1,step22<0,128,128,1,false,2,true>);
 info(2,step22<4,128,128,1,false,2,true>);
 info(3,step22<7,128,128,1,false,2,true>);
 const int order[4][4]={{0,1,3,2},{1,2,0,3},{2,3,1,0},{3,0,2,1}};
 for(int j=-1;j<4;j++){
   double time[4]={};
   for (int k=0;k<(j<0?16:32);k++) {
    for(int q=0;q<4;q++){
      const int sel=order[k%4][q];
      CK(cudaEventRecord(st));
      for(int p=0;p<192;p++)one(sel,p);
      CK(cudaGetLastError());CK(cudaEventRecord(en));CK(cudaEventSynchronize(en));
      float ms; CK(cudaEventElapsedTime(&ms,st,en));
      time[sel]+=ms/1000.;
    }
   }
   if(j>=0){
    printf("quartile %d",j);
    for(int sel=0;sel<4;sel++)printf(" %.5f",macs*double(32*192)/time[sel]/1e12);
    printf("\n");fflush(stdout);
   }
 }
 CK(cudaFree(pa));CK(cudaFree(pb));CK(cudaFree(a));CK(cudaFree(b));CK(cudaFree(h));CK(cudaEventDestroy(st));CK(cudaEventDestroy(en));
}
}
int main(){neuro::fullk::test();}