"""Compile the exact app_main LRC3 queue block with a fake main-task router."""
import argparse,pathlib,subprocess,sys
root=pathlib.Path(__file__).resolve().parents[3]
app=root/'firmware/flight_link/mid_baseline/field_agent/idf/main/app_main.c'
text=app.read_text(encoding='utf8')
start=text.index('typedef struct { uint8_t dst[6]; uint16_t len; uint8_t payload[FC_SEND_PAYLOAD]; } lora_send_job;')
end=text.index('static int target_boot_find(',start)
block=text[start:end]
field_source=(root/'firmware/flight_link/mid_baseline/field_agent/idf/main/field_runtime.inc').read_text(encoding='utf8')
start=field_source.index('static int field_submit(mid_id dst,const uint8_t*bytes,unsigned len){')
field_submit_source=field_source[start:field_source.index('\n',start)]
start=text.index(' if(ok&&cmd&&(!strcmp(cmd,"lora_ref_status")||!strcmp(cmd,"lora_ref_config")))')
end=text.index('\n }',start)+3
status_block=text[start:end]
pre=r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include "mid.h"
#include "source_route.h"
#include "flight_control.h"
#define pdTRUE 1
typedef void *QueueHandle_t;
typedef struct { char name[16][64]; double number[16]; int is_null[16],count; } cJSON;
static uint32_t field_last_seq=42;
static int route_mode,active,last_event_success,last_event_confirm;
static uint32_t sequence,boot=7;static mid_id self={{2,0,0,0,0,1}};static sr_node router;
#define MID_DISPLAY_EV_TX_QUEUED 1
static uint64_t millis(void){return 150;}
static void route_tick(void){}
static void observation(const char*name,int kind,const mid_packet*p,const mid_id*next,int code){(void)name;(void)kind;(void)p;(void)next;(void)code;}
static cJSON scratch;
static int xQueueSend(QueueHandle_t,const void*,unsigned);
static int xQueueReceive(QueueHandle_t,void*,unsigned);
'''+field_submit_source+r'''
static cJSON* event(const char*name){memset(&scratch,0,sizeof scratch);last_event_success=!strcmp(name,"lora_route_submit_accepted");return &scratch;}
static void field_id(cJSON*j,const char*k,mid_id id){(void)j;(void)k;(void)id;}
static void record(cJSON*j,const char*k,double n,int nullv){assert(j->count<16);snprintf(j->name[j->count],64,"%s",k);j->number[j->count]=n;j->is_null[j->count++]=nullv;}
static void cJSON_AddNumberToObject(cJSON*j,const char*k,double n){record(j,k,n,0);}
static void cJSON_AddNullToObject(cJSON*j,const char*k){record(j,k,0,1);}
static void cJSON_AddBoolToObject(cJSON*j,const char*k,int v){if(!strcmp(k,"destination_confirmed"))last_event_confirm=v;record(j,k,v,0);}
static void output(cJSON*j){(void)j;}
static void lora_ref_status(cJSON*j){(void)j;}
'''
post=r'''
static lora_send_job queued[4];static unsigned head,count;static int queue_marker;
static int xQueueSend(QueueHandle_t q,const void*p,unsigned timeout){(void)timeout;if(q!=&queue_marker||count==4)return 0;queued[(head+count)%4]=*(const lora_send_job*)p;count++;return 1;}
static int xQueueReceive(QueueHandle_t q,void*p,unsigned timeout){(void)timeout;if(q!=&queue_marker||!count)return 0;*(lora_send_job*)p=queued[head];head=(head+1)%4;count--;return 1;}
static void status(cJSON*res){int ok=1;const char*cmd="lora_ref_status";
'''+status_block+r'''
}
static int lookup(cJSON*j,const char*k,int*isnull){for(int i=0;i<j->count;i++)if(!strcmp(j->name[i],k)){*isnull=j->is_null[i];return (int)j->number[i];}assert(0);return 0;}
static void put32(uint8_t*p,uint32_t x){for(unsigned i=0;i<4;i++)p[i]=(uint8_t)(x>>(8*i));}
static size_t frame(uint8_t *b,const uint8_t *mac,unsigned len,unsigned id){size_t total=48u+len;memset(b,0,total);memcpy(b,"LRC3",4);b[4]=1;b[5]=3;b[6]=(uint8_t)total;memcpy(b+8,mac,6);put32(b+16,7);put32(b+20,11);put32(b+24,id);put32(b+32,60000);b[36]=2;b[41]=2;b[42]=(uint8_t)len;memset(b+44,0x5a,len);put32(b+total-4,fc_crc32(b,total-4));return total;}
int main(void){
 const uint8_t mac[6]={2,0,0,0,0,1},dst[6]={2,0,0,0,0,2};uint8_t b[173],ack[48],payload[125];memset(payload,0x5a,sizeof payload);uint32_t seq=123;int nullv=0;
 assert(!lora_send_enqueue(dst,payload,1,&seq));lora_send_queue=&queue_marker;
 cJSON state={0};status(&state);lookup(&state,"lora_route_last_result",&nullv);assert(nullv);
 fc_state fc;fc_init(&fc,mac,7);fc_report_sent(&fc,11,100);fc_set_send_handler(&fc,lora_send_enqueue);
 size_t n=frame(b,mac,0,1);assert(fc_receive_send(&fc,b,n,101,ack)==1&&ack[32]==2&&ack[36]==0);assert(count==1);
 route_mode=0;active=1;lora_send_tick();assert(lora_route_submit_attempted==1&&lora_route_submit_rejected==1&&lora_route_last_seq==0&&!last_event_success&&!last_event_confirm);assert(lookup(&scratch,"code",&nullv)==-1&&!nullv);lookup(&scratch,"seq",&nullv);assert(nullv);
 n=frame(b,mac,124,2);assert(fc_receive_send(&fc,b,n,102,ack)==1&&ack[32]==2&&count==1);
 route_mode=1;sr_init(&router,self,boot,27);mid_id dest={{2,0,0,0,0,2}};sr_neighbor(&router,dest,8,1);lora_send_tick();assert(lora_route_submit_accepted==1&&lora_route_last_seq==1&&last_event_success&&!last_event_confirm);assert(lookup(&scratch,"seq",&nullv)==1&&!nullv);sr_out packet;assert(sr_next_tx(&router,&packet,150)&&packet.packet.len==124&&packet.packet.payload[0]==0x5a);sr_tx_result(&router,&packet,1,150);
 n=frame(b,mac,0,3);assert(fc_receive_send(&fc,b,n,103,ack)==1&&ack[32]==2);lora_send_tick();assert(lora_route_submit_accepted==2&&lora_route_last_seq==2);assert(sr_next_tx(&router,&packet,150)&&packet.packet.len==0);sr_tx_result(&router,&packet,1,150);
 assert(!lora_send_enqueue(dst,payload,125,&seq));assert(!lora_send_enqueue(dst,payload,1,NULL));
 for(int i=0;i<4;i++){assert(lora_send_enqueue(dst,payload,1,&seq));}assert(!lora_send_enqueue(dst,payload,1,&seq));lora_send_tick();
 memset(&state,0,sizeof state);status(&state);assert(lookup(&state,"lora_route_submit_attempted",&nullv)==7&&!nullv);assert(lookup(&state,"lora_route_submit_rejected",&nullv)==1);assert(lookup(&state,"lora_route_last_seq",&nullv)==6&&!nullv);
 puts("PASS real app queue block + real LRC3 parser: zero/124/125 bytes, queue full, route reject/success, status and unconfirmed endpoint");return 0;
}
'''
ap=argparse.ArgumentParser();ap.add_argument('--out',required=True);args=ap.parse_args();out=pathlib.Path(args.out);out.mkdir(parents=True,exist_ok=True)
fixture=out/'app_bridge_fixture.c';fixture.write_text(pre+block+post,encoding='utf8')
f=root/'firmware/flight_link/mid_baseline/field_agent/lora_ref';agent=f.parent;cmd=['gcc','-std=c99','-O2','-Wall','-Wextra','-Werror','-I'+str(root/'firmware/flight_link/mid_baseline'),'-I'+str(agent),'-I'+str(f),str(fixture),str(f/'flight_control.c'),str(agent/'source_route.c'),str(root/'firmware/flight_link/mid_baseline/mid.c'),'-o',str(out/'app_bridge_test.exe')]
build=subprocess.run(cmd,capture_output=True,text=True);(out/'app_bridge_compile.log').write_text(build.stdout+build.stderr,encoding='utf8')
if build.returncode:print(build.stderr);sys.exit(build.returncode)
run=subprocess.run([str(out/'app_bridge_test.exe')],capture_output=True,text=True);(out/'app_bridge_test.log').write_text(run.stdout+run.stderr,encoding='utf8');print(run.stdout+run.stderr,end='');sys.exit(run.returncode)
