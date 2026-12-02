/* Host-only direct-route exercise for LRC3's zero and 124-byte payload bounds. */
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "source_route.h"
#include "lora_ref/flight_control.h"

int main(void){
 mid_id a={{2,0,0,0,0,1}},b={{2,0,0,0,0,2}};sr_node src,dst;sr_init(&src,a,7,27);sr_init(&dst,b,8,27);
 sr_neighbor(&src,b,8,1);sr_neighbor(&dst,a,7,1);uint8_t payload[FC_SEND_PAYLOAD],wire[250];memset(payload,0x5a,sizeof payload);
 for(unsigned round=0;round<2;round++){
  unsigned len=round?FC_SEND_PAYLOAD:0;assert(!sr_submit(&src,b,round+1,payload,len,10+round));
  sr_out out;assert(sr_next_tx(&src,&out,10+round));assert(out.packet.len==len&&mid_equal(out.next,b));
  int n=sr_encode(&out.packet,wire,sizeof wire);assert(n>0);assert(!sr_receive(&dst,a,wire,(size_t)n,10+round));
  sr_event e;int found=0;while(sr_next_event(&dst,&e))if(e.type==SR_DELIVERED){assert(e.len==len);if(len)assert(!memcmp(e.payload,payload,len));found++;}
  assert(found==1);sr_tx_result(&src,&out,1,10+round);
 }
 assert(FC_SEND_PAYLOAD+6<=MID_PAYLOAD);puts("PASS real source-route host delivery at 0 and 124 bytes; no physical RF");return 0;
}
