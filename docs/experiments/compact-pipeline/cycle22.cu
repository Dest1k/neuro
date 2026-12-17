#include <cuda.h>
#include <chrono>
#include "fullk_kernel.cu"
#include <vector>
#include <stdio.h>
#include <stdlib.h>
#include <algorithm>

#include "noise_fuse.cu"
#include "jackpot.cu"

namespace {
template<int V> __global__ void fetch22(JackpotScan previous, NoiseWords words,
                                         std::int8_t* uniform, std::uint32_t* pairs, const int8_t* src, int8_t* dst) {
    constexpr int entries=4096/V;
    const int p=blockIdx.x * blockDim.x + threadIdx.x;
    if(p<entries){
        using U = std::conditional_t<V==16,uint4,std::conditional_t<V==8,uint2,unsigned>>;
        reinterpret_cast<U*>(dst)[p]=reinterpret_cast<const U*>(src)[p];
        return;
    }
    const int index=p-entries;
    if (index < previous.tiles)
        scan_jackpot_tile<true>(previous, index);
    else
        fuse_uniform_item<true>(index - previous.tiles, words, compact_rows, neuro::noise::kInner, uniform, pairs);
}
}
namespace neuro::fullk{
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
 unsigned *pairs,*winner;
 int8_t *sig,*uniform,*source;
 CK(cudaMalloc(&pairs,8192*4));CK(cudaMalloc(&uniform,1536*128));
 CK(cudaMalloc(&winner,192*4));CK(cudaMemset(winner,255,192*4));
 CK(cudaMalloc(&sig,64*4096));
 int8_t* mapped;CK(cudaHostAlloc(&source,192*4096,cudaHostAllocMapped));std::copy_n(v.data()+64*4096,192*4096,source);
 CK(cudaHostGetDevicePointer(&mapped,source,0));
 CK(cudaMemcpy(sig,v.data(),64*4096,cudaMemcpyHostToDevice));
 CompactRows maps[64]={};
 for(int i=0;i<64;i++){
    if(i>0)maps[i]=maps[i-1];
    maps[i].slot[(41*(i%37))%1536]=i+1;
 }
 uint8_t seed[32]={4,2,1},label[32]={12,7},bound[32]={};


 auto one=[&](int sel,int j){
   seed[0]=j;
   const int slot=j%64;
   auto& packed=maps[slot];
   int8_t *dst=sig+4096*slot;
   const int8_t *src=mapped+4096*j;
   if(sel<=0 || j%32==0) CK(cudaMemcpyAsync(dst,source+4096*j,4096,cudaMemcpyHostToDevice));
   if(sel<0 || j%32==0) {
      CK(launch_fuse_noisy_a(sig,seed,label,rows,4096,128,pairs,uniform,pa,nullptr,&packed,true));
   } else {
      NoiseWords next{};
      JackpotScan prev{h,winner+j-1,61440,{},{}};
      std::copy_n(seed,32,next.key);std::copy_n(label,32,next.label);
      std::copy_n(seed,32,prev.seed);prev.seed[0]=j-1;std::copy_n(bound,32,prev.bound);
      switch(sel){
        case 0:scan_and_uniform_kernel<<<528,128>>>(prev,next,uniform,pairs); break;
        case 1:fetch22<16><<<530,128>>>(prev,next,uniform,pairs,src,dst); break;
        case 2:fetch22<8><<<532,128>>>(prev,next,uniform,pairs,src,dst); break;
        case 3:fetch22<4><<<536,128>>>(prev,next,uniform,pairs,src,dst); break;
      }
      fuse_apply_quad_kernel<4,CompactRows,true><<<dim3(4,384),256>>>(rows,4096,sig,pairs,uniform,pa,packed);
   }
   CK(launch_packed_fullk(pa,pb,h,nullptr,shape,nullptr));
   if(sel<0||j%32==31) CK(launch_jackpot_scan(h,61440,seed,bound,winner+j,nullptr));
 };
 unsigned want[192]={}, found[192]={};
 bound[1]=2;
 for(int i=-1;i<4;i++){
   CK(cudaMemset(sig,0,64*4096));
   CK(cudaMemset(winner,255,192*4));
   for(int j=0;j<192;j++) one(i,j);
   CK(cudaMemcpy(found,winner,sizeof(found),cudaMemcpyDeviceToHost));
   CK(cudaMemcpy(candidate.data(),h,rows*cols,cudaMemcpyDeviceToHost));
   std::vector<int8_t> sr(64*4096);
   CK(cudaMemcpy(sr.data(),sig,sr.size(),cudaMemcpyDeviceToHost));
   if(!std::equal(sr.begin(),sr.end(),source+128*4096)) exit(20);
   if(i==-1){
    std::copy_n(found,192,want);
    reference=candidate;
    printf("misses %d\n",int(std::count(want,want+192,0xffffffffu)));
    int cpu=neuro::jackpot::first_tile_at_most(candidate.data(),rows,cols,seed,bound);
    if((unsigned)cpu!=want[191])exit(10);
   }
   if(candidate!=reference||!std::equal(found,found+192,want)){printf("mismatch mode=%d\n",i);exit(9);}
 }
 printf("matched 1966080 words and 192 winners\n");
 bound[1]=0;CK(cudaMemset(winner,255,192*4));
 const int order[4][4]={{2,3,1,0},{3,0,2,1},{0,1,3,2},{1,2,0,3}};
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
 CK(cudaMemcpy(found,winner,sizeof(found),cudaMemcpyDeviceToHost)); if(std::count(found,found+192,0xffffffffu)!=192)exit(11);
 CK(cudaFree(pairs));CK(cudaFree(uniform));CK(cudaFree(winner));CK(cudaFree(sig));CK(cudaFreeHost(source));
 CK(cudaFree(pa));CK(cudaFree(pb));CK(cudaFree(a));CK(cudaFree(b));CK(cudaFree(h));CK(cudaEventDestroy(st));CK(cudaEventDestroy(en));
}
}
int main(){neuro::fullk::test();}