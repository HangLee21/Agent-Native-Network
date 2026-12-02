/* Stubs absent from the legacy worker fixture after the port API evolved. */
#include "port.h"
int lref_port_active(void){return 0;}
int lref_port_switch(const lref_config *c){return lref_port_apply(c);}
int lref_port_health(uint16_t *v,int16_t *t){(void)v;(void)t;return 1;}
