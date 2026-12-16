/* Both dispatch and capture run in app_main. A reboot discards every sample.
 * LRN1 GPS reserved bytes 18,19: 0x80 | battery (127 absent), age in 100ms.
 * Legacy firmware leaves both bytes zero. No extra airtime beyond GPS block. */
static lrn1_gps fc_sample;
static uint64_t fc_received_ms;
static uint32_t fc_sequence;
static int fc_put_gps(cJSON *cmd,const char **why) {
    cJSON *arr=cJSON_GetObjectItemCaseSensitive(cmd,"sample");
    static const int32_t lo[]={1,1,0,-900000000,-1800000000,-32768,0,0,0,0,0,0,0};
    static const uint32_t hi[]={UINT32_MAX,UINT32_MAX,7,900000000,1800000000,32767,65535,65535,255,255,255,127,49};
    int64_t v[13];
    *why="invalid_gps_sample";
    if (!cJSON_IsArray(arr)||cJSON_GetArraySize(arr)!=13) return 0;
    for (int i=0;i<13;i++) {
        cJSON *x=cJSON_GetArrayItem(arr,i);
        if (!cJSON_IsNumber(x)||!(x->valuedouble>=lo[i] && x->valuedouble<=hi[i])) return 0;
        v[i]=(int64_t)x->valuedouble;
        if ((double)v[i]!=x->valuedouble) return 0;
    }
    if(v[0]!=own_boot || v[1]<=fc_sequence || (v[11]>100 && v[11]!=127))return 0;
    if(v[2]!=0 && v[2]!=3 && v[2]!=7)return 0;
    if(v[2] && ((!v[3]&&!v[4]) || (v[7]>=36000 && v[7]!=65535)))return 0;
    fc_sample=(lrn1_gps){.flags=v[2],.lat_e7=v[2]?v[3]:0,.lon_e7=v[2]?v[4]:0,
        .alt_m=v[2]?v[5]:0,.speed_cms=v[2]?v[6]:65535,.heading_cdeg=v[2]?v[7]:65535,
        .sats=v[8],.hdop_x10=v[9],.vdop_x10=v[10],.fc_battery=128|v[11],.fc_age=v[12]};
    fc_sequence=(uint32_t)v[1]; fc_received_ms=ms();
    *why=NULL;
    return 1;
}
int lrn1_platform_gps(lrn1_gps *out) {
    uint64_t now=ms();
    if (!fc_sequence || now<fc_received_ms || now-fc_received_ms>=5000)return 0;
    uint32_t age=fc_sample.fc_age+(uint32_t)((now-fc_received_ms+99)/100);
    if(age>=50)return 0;
    *out=fc_sample; out->fc_age=(uint8_t)age;
    return 1;
}
