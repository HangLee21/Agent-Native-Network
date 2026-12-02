/* Real port.c command sequencing against fake LR11xx and GPIO APIs. */
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "../mid_baseline/field_agent/lora_ref/port.c"
static int mode,irq_gpio,ops,rx_timeout,payload_length,tx_timeout,write_length;
static lr11xx_system_irq_mask_t fake_irq,cleared;
enum { STANDBY=1,RX=2,TX=3 };
int gpio_get_level(int pin){return pin==GPIO_NUM_14?irq_gpio:0;}
int gpio_set_level(int pin,int v){(void)pin;(void)v;return 0;}
int gpio_config(const gpio_config_t*c){(void)c;return 0;}
int64_t esp_timer_get_time(void){return 100000;}
void vTaskDelay(unsigned n){(void)n;}
void esp_rom_delay_us(unsigned n){(void)n;}
int spi_device_polling_transmit(spi_device_handle_t d,spi_transaction_t*t){(void)d;(void)t;return 0;}
int spi_bus_initialize(int h,const spi_bus_config_t*c,int dma){(void)h;(void)c;(void)dma;return 0;}
int spi_bus_add_device(int h,const spi_device_interface_config_t*c,spi_device_handle_t*d){(void)h;(void)c;(void)d;return 0;}
int spi_bus_free(int h){(void)h;return 0;}
lr11xx_status_t lr11xx_system_set_standby(const void*c,lr11xx_system_standby_cfg_t x){(void)c;(void)x;assert(mode!=TX);mode=STANDBY;ops++;return LR11XX_STATUS_OK;}
lr11xx_status_t lr11xx_radio_set_lora_pkt_params(const void*c,const lr11xx_radio_pkt_params_lora_t*p){(void)c;assert(mode==STANDBY);payload_length=p->pld_len_in_bytes;ops++;return LR11XX_STATUS_OK;}
lr11xx_status_t lr11xx_system_clear_irq_status(const void*c,const lr11xx_system_irq_mask_t x){(void)c;cleared=x;fake_irq&=~x;ops++;return LR11XX_STATUS_OK;}
lr11xx_status_t lr11xx_radio_set_rx_with_timeout_in_rtc_step(const void*c,uint32_t x){(void)c;assert(mode==STANDBY);rx_timeout=(int)x;mode=RX;ops++;return LR11XX_STATUS_OK;}
uint32_t lr11xx_radio_get_lora_time_on_air_in_ms(const lr11xx_radio_pkt_params_lora_t*p,const lr11xx_radio_mod_params_lora_t*m){(void)p;(void)m;return 77;}
lr11xx_status_t lr11xx_regmem_write_buffer8(const void*c,const uint8_t*b,uint8_t n){(void)c;(void)b;assert(mode==STANDBY);write_length=n;ops++;return LR11XX_STATUS_OK;}
lr11xx_status_t lr11xx_radio_set_tx(const void*c,uint32_t timeout){(void)c;assert(mode==STANDBY);tx_timeout=(int)timeout;mode=TX;ops++;return LR11XX_STATUS_OK;}
lr11xx_status_t lr11xx_system_get_status(const void*c,lr11xx_system_stat1_t*a,lr11xx_system_stat2_t*b,lr11xx_system_irq_mask_t*i){(void)c;(void)a;(void)b;*i=fake_irq;return LR11XX_STATUS_OK;}
lr11xx_status_t lr11xx_radio_get_rx_buffer_status(const void*c,lr11xx_radio_rx_buffer_status_t*b){(void)c;b->pld_len_in_bytes=53;b->buffer_start_pointer=4;return LR11XX_STATUS_OK;}
lr11xx_status_t lr11xx_regmem_read_buffer8(const void*c,uint8_t*b,uint8_t offset,uint8_t len){(void)c;assert(offset==4&&len==53);memset(b,0x42,len);return LR11XX_STATUS_OK;}
lr11xx_status_t lr11xx_radio_get_lora_pkt_status(const void*c,lr11xx_radio_pkt_status_lora_t*s){(void)c;memset(s,0,sizeof(*s));s->rssi_pkt_in_dbm=-43;s->snr_pkt_in_db=9;return LR11XX_STATUS_OK;}
int main(void){
 applied=(lref_config){.role=2,.frequency=470500000,.bw=125000,.sf=7,.cr=5,.preamble=8};active=1;mode=STANDBY;
 assert(!lref_port_listen()&&mode==RX&&rx_timeout==0xffffff&&payload_length==208);
 uint8_t bytes[208]={0};uint32_t toa=0;
 assert(!lref_port_tx(bytes,53,&toa)&&toa==77&&mode==TX&&payload_length==53&&write_length==53&&tx_timeout==1077);
 fake_irq=0;assert(lref_port_tx_done()==0&&mode==TX);
 fake_irq=LR11XX_SYSTEM_IRQ_TX_DONE;assert(lref_port_tx_done()==1&&cleared==LR11XX_SYSTEM_IRQ_TX_DONE);mode=STANDBY;
 assert(!lref_port_listen()&&mode==RX&&payload_length==208);
 unsigned n=0;int rssi=0,snr=0;irq_gpio=1;fake_irq=LR11XX_SYSTEM_IRQ_RX_DONE;
 assert(lref_port_rx(bytes,&n,&rssi,&snr)==1&&n==53&&rssi==-43&&snr==9&&bytes[0]==0x42);
 fake_irq=LR11XX_SYSTEM_IRQ_CRC_ERROR;assert(lref_port_rx(bytes,&n,&rssi,&snr)==-2);
 irq_gpio=0;assert(lref_port_rx(bytes,&n,&rssi,&snr)==0);
 mode=TX;fake_irq=LR11XX_SYSTEM_IRQ_TIMEOUT;assert(lref_port_tx_done()==-1);
 puts("PASS real port RX continuous parameters, TX_DONE ordering, IRQ receive and timeout using fake LR11xx");return 0;
}
