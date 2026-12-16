#include "flight_control.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>
static void put16(uint8_t*p,uint16_t x){p[0]=(uint8_t)x;p[1]=(uint8_t)(x>>8);}
static uint16_t get16(const uint8_t*p){return (uint16_t)(p[0]|((uint16_t)p[1]<<8));}
static void put32(uint8_t*p,uint32_t x){for(unsigned i=0;i<4;i++)p[i]=(uint8_t)(x>>(8*i));}
static uint32_t get32(const uint8_t*p){return (uint32_t)p[0]|((uint32_t)p[1]<<8)|((uint32_t)p[2]<<16)|((uint32_t)p[3]<<24);}
static void sign_frame(uint8_t*p){put32(p+44,fc_crc32(p,44));}
static void command(uint8_t*p,const uint8_t*mac,uint32_t id){memset(p,0,48);memcpy(p,"LRC2",4);p[4]=1;p[5]=1;put16(p+6,48);memcpy(p+8,mac,6);put32(p+16,7);put32(p+20,10);put32(p+24,id);put32(p+32,5000);put32(p+36,0x12345678);sign_frame(p);}
static unsigned sent_calls;static uint32_t sent_seq;
static int send_ok(const uint8_t dst[6],const uint8_t *payload,size_t len,uint32_t *seq){
    sent_calls++;if(len!=5||memcmp(payload,"hello",5)||dst[5]!=9)return 0;*seq=77;return 1;
}
static void send_command(uint8_t*p,const uint8_t*mac,uint32_t id,uint32_t boot,uint32_t report,uint32_t ttl,const uint8_t*dst,const uint8_t*n,uint8_t payload_len){
    size_t len=48u+payload_len;memset(p,0,len);memcpy(p,"LRC3",4);p[4]=1;p[5]=3;put16(p+6,(uint16_t)len);
    memcpy(p+8,mac,6);put32(p+16,boot);put32(p+20,report);put32(p+24,id);put32(p+32,ttl);memcpy(p+36,dst,6);
    p[42]=payload_len;memcpy(p+44,n,payload_len);put32(p+len-4,fc_crc32(p,len-4));
}
int main(void){
 const uint8_t mac[6]={0x90,0xda,0x72,0x48,0xa5,0x20};uint8_t b[48],out[48];fc_state s;
 assert(fc_crc32((const uint8_t*)"123456789",9)==0xcbf43926u);fc_init(&s,mac,7);fc_report_sent(&s,10,1000);command(b,mac,1);
 assert(fc_receive(&s,b,48,1001,3,out)==1);assert(!memcmp(out,"LRA2",4)&&get32(out+32)==2&&get32(out+36)==0x12345678&&get32(out+44)==fc_crc32(out,44));
 assert(fc_receive(&s,b,48,1002,3,out)==2&&out[14]==1&&s.executed==1&&s.duplicates==1);
 b[36]^=1;sign_frame(b);assert(fc_receive(&s,b,48,1003,3,out)==0&&s.executed==1);
 command(b,mac,2);assert(!fc_receive(&s,b,47,1004,3,out));b[44]^=1;assert(!fc_receive(&s,b,48,1004,3,out));
 command(b,mac,2);put32(b+16,8);sign_frame(b);assert(!fc_receive(&s,b,48,1004,3,out));
 command(b,mac,2);put32(b+20,11);sign_frame(b);assert(!fc_receive(&s,b,48,1004,3,out));
 command(b,mac,2);assert(!fc_receive(&s,b,48,6001,3,out));
 fc_init(&s,mac,7);fc_report_sent(&s,10,1000);for(unsigned i=1;i<=16;i++){command(b,mac,i);assert(fc_receive(&s,b,48,1001,3,out)==1);}command(b,mac,17);assert(!fc_receive(&s,b,48,1001,3,out)&&s.full==1);assert(!fc_receive(&s,b,48,6001,3,out));
 fc_report_sent(&s,11,6001);command(b,mac,17);put32(b+20,11);sign_frame(b);assert(fc_receive(&s,b,48,6001,3,out)==1);
 command(b,mac,18);b[5]=2;put32(b+20,11);put32(b+36,0);sign_frame(b);assert(fc_receive(&s,b,48,6002,3,out)==1&&get32(out+36)==3);
 command(b,mac,19);b[5]=3;put32(b+20,11);sign_frame(b);assert(!fc_receive(&s,b,48,6003,3,out));
 /* LRC3 send command: target binding, anchor, payload, dedupe, capacity and receipt. */
 {uint8_t f[173],lra[48],dst[6]={0x02,0,0,0,0,9};uint8_t payload[5]={'h','e','l','l','o'},big[125]={0};
  fc_init(&s,mac,7);fc_report_sent(&s,10,1000);fc_set_send_handler(&s,send_ok);sent_calls=0;sent_seq=0;
  send_command(f,mac,1,7,10,5000,dst,payload,5);
  assert(fc_receive_send(&s,f,53,1001,lra)==1);assert(!memcmp(lra,"LRA3",4)&&get32(lra+32)==2&&get32(lra+36)==77&&get32(lra+44)==fc_crc32(lra,44));
  assert(sent_calls==1);
  assert(fc_receive_send(&s,f,53,1002,lra)==2&&get16(lra+14)==1&&sent_calls==1);
  payload[4]='x';send_command(f,mac,1,7,10,5000,dst,payload,5);assert(!fc_receive_send(&s,f,53,1003,lra));payload[4]='o';
  send_command(f,mac,2,7,10,5000,dst,payload,5);f[52]^=1;assert(!fc_receive_send(&s,f,53,1004,lra));
  send_command(f,mac,3,8,10,5000,dst,payload,5);assert(!fc_receive_send(&s,f,53,1004,lra));
  send_command(f,mac,4,7,11,5000,dst,payload,5);assert(!fc_receive_send(&s,f,53,1004,lra));
  send_command(f,mac,5,7,10,5000,dst,payload,5);assert(!fc_receive_send(&s,f,53,6002,lra));
  send_command(f,mac,6,7,10,5000,mac,payload,5);assert(!fc_receive_send(&s,f,53,1004,lra));
  send_command(f,mac,7,7,10,5000,dst,big,125);assert(!fc_receive_send(&s,f,173,1004,lra));
  fc_init(&s,mac,7);fc_report_sent(&s,10,1000);fc_set_send_handler(&s,NULL);send_command(f,mac,8,7,10,5000,dst,payload,5);
  assert(fc_receive_send(&s,f,53,1001,lra)==1&&get32(lra+32)==3&&s.send_rejected==1);
  fc_set_send_handler(&s,send_ok);for(unsigned i=9;i<12;i++){send_command(f,mac,i,7,10,5000,dst,payload,5);assert(fc_receive_send(&s,f,53,1001,lra)==1);}
  send_command(f,mac,12,7,10,5000,dst,payload,5);assert(!fc_receive_send(&s,f,53,1001,lra)&&s.send_full==1);
 }
 puts("PASS CRC, targeting, boot, freshness, duplicate/conflict, capacity, expiry, status and command whitelist; LRC3 send path");return 0;
}
