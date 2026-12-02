/* Real LoRa worker with a simulated half-duplex radio. No hardware or RF. */
#include <assert.h>
#include <setjmp.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include "../mid_baseline/field_agent/lora_ref/runtime.c"

static jmp_buf finished;
static uint64_t clock_ms;
static int scenario, settings_pending, report_taken, injected_foreign, injected_control;
static int radio_mode, tx_type, polls, report_done, ack_done, rearm_count, rx_events, send_calls;
static config_job setting;
static int q_settings, q_frames, q_events;
static uint8_t command[53];
enum { RADIO_OFF, RADIO_RX, RADIO_TX, RADIO_STANDBY };

static void put32le(uint8_t *p,uint32_t v){for(unsigned i=0;i<4;i++)p[i]=(uint8_t)(v>>(8*i));}
static void build_command(const uint8_t *mac){
 memset(command,0,sizeof command);memcpy(command,"LRC3",4);command[4]=1;command[5]=3;command[6]=53;
 memcpy(command+8,mac,6);put32le(command+16,7);put32le(command+20,11);put32le(command+24,8);
 put32le(command+32,60000);command[36]=2;command[41]=2;command[42]=5;memcpy(command+44,"hello",5);
 put32le(command+49,fc_crc32(command,49));
}
static int handler(const uint8_t dst[6],const uint8_t *p,size_t n,uint32_t *seq){
 assert(dst[0]==2&&dst[5]==2&&n==5&&!memcmp(p,"hello",5));send_calls++;if(scenario==4)return 0;*seq=77;return 1;
}
int64_t esp_timer_get_time(void){return (int64_t)clock_ms*1000;}
void vTaskDelay(unsigned n){clock_ms+=n;if(clock_ms>(scenario==5?4500u:scenario==2?2500u:350u))longjmp(finished,1);}
int xQueueSend(QueueHandle_t q,const void *p,unsigned t){int kind;(void)t;memcpy(&kind,p,sizeof(kind));if(q==&q_events&&kind==0)rx_events++;return pdTRUE;}
int xQueueReceive(QueueHandle_t q,void *p,unsigned t){
 (void)t;if(q==&q_settings&&settings_pending){memcpy(p,&setting,sizeof setting);settings_pending=0;return pdTRUE;}
 if(q==&q_frames&&(scenario==1||scenario==2||scenario==4||scenario==5||scenario==6)&&!report_taken){frame_job j={.len=48,.seq=11,.generation=1,.sampled=clock_ms};memcpy(j.bytes,"LRN1",4);memcpy(p,&j,sizeof j);report_taken=1;return pdTRUE;}return 0;
}
int xQueueReset(QueueHandle_t q){(void)q;return pdTRUE;}
QueueHandle_t xQueueCreate(unsigned c,unsigned n){(void)c;(void)n;return NULL;}
int xQueueOverwrite(QueueHandle_t q,const void*p){(void)q;(void)p;return pdTRUE;}
int xTaskCreate(void(*fn)(void*),const char*n,unsigned s,void*a,unsigned p,void*h){(void)fn;(void)n;(void)s;(void)a;(void)p;(void)h;return 0;}
int esp_task_wdt_add(void*p){(void)p;return 0;}int esp_task_wdt_delete(void*p){(void)p;return 0;}
int esp_task_wdt_reset(void){return 0;}int esp_task_wdt_status(void*p){(void)p;return -1;}
int lref_port_apply(const lref_config*c){assert(c->role==1||c->role==2);radio_mode=RADIO_RX;return 0;}
int lref_port_active(void){return radio_mode!=RADIO_OFF;}
int lref_port_switch(const lref_config*c){return lref_port_apply(c);}
void lref_port_off(void){radio_mode=RADIO_OFF;}
int lref_port_health(uint16_t*v,int16_t*t){(void)v;(void)t;return 1;}
void lrn1_set_delay(uint8_t*b,unsigned n,uint32_t d){(void)b;(void)n;(void)d;}
int lref_port_rx(uint8_t*b,unsigned*n,int*rssi,int*snr){
 assert(radio_mode==RADIO_RX);*rssi=-42;*snr=9;
 if(!injected_foreign){memset(b,0,48);memcpy(b,"TEST",4);*n=48;injected_foreign=1;return 1;}
 if((scenario==1||scenario==4||scenario==5||scenario==6)&&report_done&&!injected_control){memcpy(b,command,sizeof command);if(scenario==6)b[52]^=1;*n=sizeof command;injected_control=1;return 1;}
 if(scenario==3&&!injected_control){memcpy(b,command,sizeof command);*n=sizeof command;injected_control=1;return 1;}
 if(scenario==3&&injected_control==1){memset(b,0,72);memcpy(b,"LRN1",4);b[4]=44;b[5]=20;b[6]=8;put32le(b+68,fc_crc32(b,68));*n=72;injected_control=2;return 1;}
 return 0;
}
int lref_port_listen(void){assert(radio_mode!=RADIO_TX);rearm_count++;radio_mode=RADIO_RX;return 0;}
int lref_port_tx(const uint8_t*b,unsigned n,uint32_t*toa){
 assert(radio_mode==RADIO_RX);radio_mode=RADIO_TX;polls=0;*toa=10;
 if(!memcmp(b,"LRN1",4)){assert(n==48);tx_type=1;}
 else{assert(n==48&&!memcmp(b,"LRA3",4));tx_type=2;if(scenario==4)assert(b[32]==3&&b[36]==0);else assert(b[32]==2&&b[36]==77);}
 return 0;
}
int lref_port_tx_done(void){
 assert(radio_mode==RADIO_TX);polls++;if(scenario==2||(scenario==5&&tx_type==2)||polls<2)return 0;
 radio_mode=RADIO_STANDBY;if(tx_type==1)report_done++;else ack_done++;return 1;
}
static void run(int which,const uint8_t mac[6]){
 scenario=which;clock_ms=100;settings_pending=1;report_taken=injected_foreign=injected_control=0;
 radio_mode=RADIO_OFF;tx_type=polls=report_done=ack_done=rearm_count=rx_events=send_calls=0;
 rx_ok=last_rx_ms=rx_bad=attempted=submitted=completed=control_ack_submitted=control_ack_done=control_ack_failed=0;
 running=0;settings=&q_settings;frames=&q_frames;events=&q_events;watch_requested=0;worker_wdt_registered=0;
 fc_init(&control,mac,7);fc_set_send_handler(&control,handler);
 setting=(config_job){.config={.role=which==3?1:2,.frequency=470500000},.generation=1};
 if(!setjmp(finished))worker(NULL);
}
int main(void){
 const uint8_t mac[6]={2,0,0,0,0,1};build_command(mac);
 run(1,mac);assert(report_done==1&&ack_done==1&&send_calls==1&&rx_ok==2&&last_rx_ms>0);
 assert(control_ack_submitted==1&&control_ack_done==1&&control_ack_failed==0&&rearm_count>=3&&running==2);
 run(2,mac);assert(report_taken&&!report_done&&submitted==1&&completed==0&&rx_ok==1);
 for(unsigned i=0;i<FC_REPORTS;i++)assert(!control.reports[i].used||control.reports[i].seq!=11);
 run(3,mac);assert(rx_ok==3&&rx_events==1&&last_rx_ms>0&&rearm_count>=3&&send_calls==0);
 run(4,mac);assert(report_done==1&&ack_done==1&&send_calls==1&&down_reject_reason==7&&control.send_rejected==1&&control_ack_done==1);
 run(5,mac);assert(report_done==1&&ack_done==0&&send_calls==1&&control_ack_submitted==1&&control_ack_done==0&&control_ack_failed==1&&running==2);
 run(6,mac);assert(report_done==1&&ack_done==0&&send_calls==0&&down_reject_reason==1&&control_ack_submitted==0&&running==2);
 puts("PASS half-duplex RX/TX_DONE ordering, role-2 LRC3/LRA3, failed-report anchor and role-1 frame accounting with status extension");
 return 0;
}
