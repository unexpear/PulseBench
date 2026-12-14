// SPDX-License-Identifier: GPL-3.0-or-later
/* Local short probes. The storage target is an inherited anonymous scratch file. */
#include <fcntl.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#include <stdint.h>
#include <time.h>
#include <unistd.h>
#include <sys/stat.h>
#include <pthread.h>
#include <stdatomic.h>
static double now(void){
    struct timespec ts; clock_gettime(CLOCK_MONOTONIC,&ts);
    return ts.tv_sec+ts.tv_nsec*1e-9;
}
#ifndef GRAPHICS
#define BLOCK (16*1024*1024)
static volatile unsigned sink;
int main(int argc,char **argv){
    if(argc!=3)return 1;
    alarm(8);
    unsigned *a=malloc(BLOCK),*b=malloc(BLOCK);
    if(!a||!b)return 1;
    for(unsigned i=0;i<BLOCK/4;i++)a[i]=i*2654435761u;
    memset(b,0,BLOCK);
    if(!strcmp(argv[1],"disk")){
        int fd=atoi(argv[2]);struct stat st;
        if(fstat(fd,&st)||!S_ISREG(st.st_mode)||st.st_nlink||st.st_size)return 2;
        double t=now();
        if(pwrite(fd,a,BLOCK,0)!=BLOCK||fdatasync(fd))return 3;
        double write_s=now()-t;
        posix_fadvise(fd,0,BLOCK,POSIX_FADV_DONTNEED);
        t=now();
        if(pread(fd,b,BLOCK,0)!=BLOCK)return 4;
        double read_s=now()-t;
        if(memcmp(a,b,BLOCK))return 5;
        printf("%.3f %.3f\n",16/write_s,16/read_s);
    }else if(!strcmp(argv[1],"memory")){
        double copy=0,latency=0;
        for(int i=0;i<32;i++){
            double t=now();memcpy(b,a,BLOCK);copy+=now()-t;
            sink^=b[i];unsigned *tmp=a;a=b;b=tmp;usleep(4000);
        }
        /* A full-period LCG creates a deterministic dependent index chain. */
        for(unsigned i=0;i<BLOCK/4;i++)a[i]=(1664525u*i+1013904223u)%(BLOCK/4);
        unsigned j=0;
        for(int i=0;i<32;i++){
            double t=now();
            for(int k=0;k<65536;k++)j=a[j];
            latency+=now()-t;usleep(4000);
        }
        sink=j;printf("%.3f %.3f\n",.5/copy,latency*1e9/(32*65536));
    }else return 6;
    free(a);free(b);return 0;
}
#else
/* Minimal EGL and OpenGL declarations for systems without development headers. */
typedef void *Handle;
extern Handle eglGetDisplay(void*),eglCreatePbufferSurface(Handle,Handle,const int*),
    eglCreateContext(Handle,Handle,Handle,const int*);
extern unsigned eglBindAPI(unsigned),eglInitialize(Handle,int*,int*),
    eglChooseConfig(Handle,const int*,Handle*,int,int*),eglMakeCurrent(Handle,Handle,Handle,Handle);
extern void glBegin(unsigned),glEnd(void),glColor3f(float,float,float),
    glVertex2f(float,float),glFinish(void),glViewport(int,int,int,int);
extern const unsigned char *glGetString(unsigned);
extern unsigned glGetError(void);
static atomic_int done;
static volatile uint64_t checksum;
static void *cpu(void *arg){
    (void)arg;
    uint64_t x=17;
    while(!atomic_load(&done)){
        for(int j=0;j<500000;j++)x=x*6364136223846793005ULL+1;
        checksum=x;usleep(1500);
    }
    return NULL;
}
int main(int argc,char **argv){
    alarm(8);
    Handle display=eglGetDisplay(NULL),cfg;int n;
    int attrs[]={0x3033,1,0x3040,8,0x3024,8,0x3038};
    int size[]={0x3057,800,0x3056,600,0x3038};
    if(!display||!eglInitialize(display,NULL,NULL)||!eglBindAPI(0x30a2)||
       !eglChooseConfig(display,attrs,&cfg,1,&n)||n!=1)return 2;
    Handle surf=eglCreatePbufferSurface(display,cfg,size);
    Handle ctx=eglCreateContext(display,cfg,NULL,NULL);
    if(!ctx||!surf||!eglMakeCurrent(display,surf,surf,ctx))return 3;
    const char *name=(const char*)glGetString(0x1f01);
    if(!name||strstr(name,"llvmpipe")||strstr(name,"softpipe")||strstr(name,"Software"))return 4;
    glViewport(0,0,800,600);
    int mixed=argc>1&&!strcmp(argv[1],"combined");
    pthread_t thread;
    if(mixed&&pthread_create(&thread,NULL,cpu,NULL))return 5;
    double active=0;
    for(int i=0;i<200;i++){
        double t=now();
        glBegin(4);
        for(int j=0;j<32;j++){
            glColor3f(j/32.f,i/200.f,.25);glVertex2f(-1,-1);
            glColor3f(.5,.7,.3);glVertex2f(1,-1);
            glColor3f(.8,.2,.4);glVertex2f(j/16.f-1,1);
        }
        glEnd();glFinish();
        if(glGetError())return 6;
        if(i>=20)active+=now()-t;
        usleep(12000);
    }
    atomic_store(&done,1);
    if(mixed)pthread_join(thread,NULL);
    printf("%.3f\n%.160s\n",180/active,name);
    return 0;
}
#endif
