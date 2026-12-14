// SPDX-License-Identifier: GPL-2.0
// Per-user cgroup accounting only. Never read packet data or change traffic.
#include <linux/bpf.h>
#define SEC(n) __attribute__((section(n),used))
struct owner { __u32 pid,protocol; char name[16]; };
struct total { __u64 rx,tx; };
#define LRU(k,v,n) struct { int (*type)[BPF_MAP_TYPE_LRU_HASH]; k *key; v *value; int (*max_entries)[n]; }
LRU(__u64,struct owner,16384) apps SEC(".maps");
LRU(__u64,struct total,16384) totals SEC(".maps");
static __u64 (*cookie)(void *)=(void *)BPF_FUNC_get_socket_cookie;
static __u64 (*task)(void)=(void *)BPF_FUNC_get_current_pid_tgid;
static long (*comm)(void *,__u32)=(void *)BPF_FUNC_get_current_comm;
static void *(*lookup)(void *,void *)=(void *)BPF_FUNC_map_lookup_elem;
static long (*update)(void *,void *,void *,__u64)=(void *)BPF_FUNC_map_update_elem;
SEC("cgroup/sock_create")
int opened(struct bpf_sock *sk) {
    if (sk->protocol!=6 && sk->protocol!=17) return 1;
    __u64 id=cookie(sk);
    struct owner owner={.pid=task()>>32,.protocol=sk->protocol};
    comm(owner.name,sizeof(owner.name));
    if(id) update(&apps,&id,&owner,BPF_ANY);
    return 1;
}
static __attribute__((always_inline)) inline int count(struct __sk_buff *skb,int incoming) {
    __u64 id=cookie(skb);
    if(!id) return 1;
    struct total *p=lookup(&totals,&id);
    if(!p) {
        struct total zero={};
        update(&totals,&id,&zero,BPF_NOEXIST);
        p=lookup(&totals,&id);
    }
    if(p) {
        if(incoming) __sync_fetch_and_add(&p->rx,(__u64)skb->len);
        else __sync_fetch_and_add(&p->tx,(__u64)skb->len);
    }
    return 1;
}
SEC("cgroup_skb/ingress") int received(struct __sk_buff *skb) {return count(skb,1);}
SEC("cgroup_skb/egress") int sent(struct __sk_buff *skb) {return count(skb,0);}
char pb_license[] SEC("license")="GPL";
