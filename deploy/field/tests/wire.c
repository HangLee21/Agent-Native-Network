#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <assert.h>
#include "lrn1_frame.h"
typedef struct { double valuedouble; } cJSON;
#define cJSON_GetObjectItemCaseSensitive(j,k) (j)
#define cJSON_IsArray(x) ((x)!=NULL)
#define cJSON_GetArraySize(x) 13
#define cJSON_GetArrayItem(x,i) (&(x)[i])
#define cJSON_IsNumber(x) ((x)!=NULL)
static uint32_t own_boot=777;
static uint64_t now=500;
static uint64_t ms(void){return now;}
#include "gps_input.h"
int nd_state(nd_peer*p,uint64_t t){return 2;}
int main(int argc,char**argv){
    assert(argc==16);
    cJSON a[13];const char *why;
    for(int i=0;i<13;i++)a[i].valuedouble=strtod(argv[i+1],NULL);
    assert(fc_put_gps(a,&why));
    assert(!fc_put_gps(a,&why));
    a[0].valuedouble++;a[1].valuedouble++;assert(!fc_put_gps(a,&why));
    now+=atoi(argv[14]);
    lrn1_status st={0};lrn1_gps gps;nd_node node={0};mt_node m={0};lrn1_result res;
    node.self.mac[0]=2;node.boot=777;node.group=1;
    for(int i=0;i<10;i++){nd_peer*p=&node.peers[i];p->used=1;p->boot=5;p->id.mac[0]=4;p->id.mac[5]=i;p->seen=now;p->confirmed=1;p->ack=now;}
    uint8_t b[208];uint32_t cursor=0;
    unsigned n=lrn1_build(&node,&m,now,NULL,16,atoi(argv[15])?&st:NULL,lrn1_platform_gps(&gps)?&gps:NULL,b,208,2,10000,&cursor,&res);
    assert(n && n<=208);lrn1_set_delay(b,n,25);
    for(unsigned i=0;i<n;i++)printf("%02x",b[i]);
}
