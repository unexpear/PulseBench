// SPDX-License-Identifier: GPL-2.0
#define _GNU_SOURCE
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>
#include <fcntl.h>
#include <poll.h>
#include <time.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <signal.h>
struct bpf_object; struct bpf_program; struct bpf_link;
extern struct bpf_object *bpf_object__open_file(const char*,const void*);
extern int bpf_object__load(struct bpf_object*);
extern struct bpf_program *bpf_object__next_program(const struct bpf_object*,struct bpf_program*);
extern struct bpf_link *bpf_program__attach_cgroup(const struct bpf_program*,int);
extern int bpf_object__find_map_fd_by_name(const struct bpf_object*,const char*);
extern int bpf_map_get_next_key(int,const void*,void*);
extern int bpf_map_lookup_elem(int,const void*,void*);
struct record { uint64_t cookie, rx, tx; uint32_t pid, proto; char name[16]; };
static struct { uint64_t generation, count; struct record rows[16384]; } reply;
_Static_assert(sizeof(struct record)==48,"ABI");
static int totals,apps;
static int start(unsigned uid){
    char path[160];
    snprintf(path,sizeof path,"/sys/fs/cgroup/user.slice/user-%u.slice/user@%u.service",uid,uid);
    int group=open(path,O_RDONLY|O_DIRECTORY|O_CLOEXEC);
    if(group<0)return -1;
    struct bpf_object *obj=bpf_object__open_file("/usr/local/libexec/pulsebench-traffic/traffic.bpf.o",NULL);
    if(!obj || bpf_object__load(obj))return -1;
    totals=bpf_object__find_map_fd_by_name(obj,"totals");
    apps=bpf_object__find_map_fd_by_name(obj,"apps");
    if(totals<0||apps<0)return -1;
    struct bpf_program *prog=NULL;
    int n=0;
    // Keep unpinned links open until process exit.
    while((prog=bpf_object__next_program(obj,prog))){
        if(!bpf_program__attach_cgroup(prog,group))return -1;
        n++;
    }
    close(group);
    struct timespec now;
    if(n!=3 || clock_gettime(CLOCK_MONOTONIC,&now))return -1;
    reply.generation=now.tv_sec*1000000000ULL+now.tv_nsec;
    return 0;
}
static void snapshot(int fd){
    uint64_t key=0,next;
    reply.count=0;
    for(int i=0;i<16384;i++){
        if(bpf_map_get_next_key(totals,i?&key:NULL,&next))break;
        key=next;
        struct record row={.cookie=key};
        if(bpf_map_lookup_elem(totals,&key,&row.rx))continue;
        bpf_map_lookup_elem(apps,&key,&row.pid);
        reply.rows[reply.count++]=row;
    }
    struct timeval timeout={.tv_sec=1};
    if(setsockopt(fd,SOL_SOCKET,SO_SNDTIMEO,&timeout,sizeof timeout))return;
    size_t left=16+reply.count*sizeof(struct record);
    const char *p=(const char*)&reply;
    while(left){
        ssize_t sent=write(fd,p,left);
        if(sent<=0)return;
        p+=sent;
        left-=sent;
    }
}
int main(int argc,char **argv){
    if(argc!=2 || !getenv("LISTEN_FDS") || atoi(getenv("LISTEN_FDS"))!=1)return 1;
    unsigned uid=strtoul(argv[1],NULL,10);
    if(!uid)return 1;
    signal(SIGPIPE,SIG_IGN);
    struct pollfd listener={3,POLLIN,0};
    while(poll(&listener,1,65000)>0){
        int fd=accept4(3,NULL,NULL,SOCK_CLOEXEC);
        if(fd<0)return 1;
        struct ucred peer;
        socklen_t len=sizeof peer;
        if(!getsockopt(fd,SOL_SOCKET,SO_PEERCRED,&peer,&len)&&peer.uid==uid){
            if(!reply.generation && start(uid)){perror("PulseBench accounting");return 1;}
            snapshot(fd);
        }
        close(fd);
    }
    return 0;
}
