#pragma once
#include <stdint.h>
typedef struct {uint64_t pin_bit_mask;int mode;} gpio_config_t;
#define GPIO_MODE_OUTPUT 1
#define GPIO_MODE_INPUT 0
#define GPIO_NUM_8 8
#define GPIO_NUM_9 9
#define GPIO_NUM_10 10
#define GPIO_NUM_11 11
#define GPIO_NUM_12 12
#define GPIO_NUM_13 13
#define GPIO_NUM_14 14
#define GPIO_NUM_36 36
int gpio_get_level(int);
int gpio_set_level(int,int);
int gpio_config(const gpio_config_t*);
