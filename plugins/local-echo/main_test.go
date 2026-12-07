package main

import (
	"bytes"
	"encoding/binary"
	"net"
	"testing"
	"time"
)

// buildDnsQuery — 最小标准查询（头 + QNAME + qtype + IN），无 EDNS。
func buildDnsQuery(tid uint16, domain string, qtype uint16) []byte {
	q := []byte{byte(tid >> 8), byte(tid), 0x01, 0x00, 0, 1, 0, 0, 0, 0, 0, 0}
	for _, label := range bytes.Split([]byte(domain), []byte(".")) {
		q = append(q, byte(len(label)))
		q = append(q, label...)
	}
	q = append(q, 0, byte(qtype>>8), byte(qtype), 0, 1)
	return q
}

// exchange — 发一问等一答（2s 截止）；超时返回 nil。
func exchange(t *testing.T, client *net.UDPConn, server *net.UDPAddr, packet []byte) []byte {
	t.Helper()
	if _, err := client.WriteToUDP(packet, server); err != nil {
		t.Fatalf("write: %v", err)
	}
	if err := client.SetReadDeadline(time.Now().Add(2 * time.Second)); err != nil {
		t.Fatalf("deadline: %v", err)
	}
	buf := make([]byte, 1500)
	n, _, err := client.ReadFromUDP(buf)
	if err != nil {
		return nil
	}
	return buf[:n]
}

// 非测试域转发必须走独立的上游 socket：监听 socket 绑在回环地址，从它向
// 公网发包 = EADDRNOTAVAIL（macOS Errno 49）。假上游记下转发包的源地址，
// 与监听地址相同即回归（同时上游不在 53 端口，按「源 = 上游 IP:53」识别
// 响应的旧逻辑也过不了本测试）。
func TestHandleDnsForwardsThroughSeparateUpstreamSocket(t *testing.T) {
	upstreamSeen := make(chan *net.UDPAddr, 4)
	upstream, err := net.ListenUDP("udp4", &net.UDPAddr{IP: net.IPv4(127, 0, 0, 1)})
	if err != nil {
		t.Fatalf("fake upstream listen: %v", err)
	}
	defer upstream.Close()
	go func() {
		buf := make([]byte, 1500)
		for {
			n, from, err := upstream.ReadFromUDP(buf)
			if err != nil {
				return
			}
			upstreamSeen <- from
			query := parseDnsQuery(buf[:n])
			if query == nil {
				continue
			}
			if _, err := upstream.WriteToUDP(buildDnsResponse(buf[:n], query, []net.IP{net.IPv4(203, 0, 113, 7)}), from); err != nil {
				return
			}
		}
	}()

	listener, err := net.ListenUDP("udp4", &net.UDPAddr{IP: net.IPv4(127, 0, 0, 1)})
	if err != nil {
		t.Fatalf("dns listener: %v", err)
	}
	defer listener.Close()
	listenAddr := listener.LocalAddr().(*net.UDPAddr)
	handleDns(listener, upstream.LocalAddr().(*net.UDPAddr), false, "127.0.0.1")

	client, err := net.ListenUDP("udp4", &net.UDPAddr{IP: net.IPv4(127, 0, 0, 1)})
	if err != nil {
		t.Fatalf("client: %v", err)
	}
	defer client.Close()

	// 非测试域 → 转发 → 上游应答按 tid 回传
	reply := exchange(t, client, listenAddr, buildDnsQuery(0x1234, "example.org", 1))
	if reply == nil {
		t.Fatalf("no reply for a forwarded query")
	}
	if tid := binary.BigEndian.Uint16(reply[0:2]); tid != 0x1234 {
		t.Fatalf("reply tid = %#x, want 0x1234", tid)
	}
	if ancount := binary.BigEndian.Uint16(reply[6:8]); ancount != 1 {
		t.Fatalf("ancount = %d, want 1", ancount)
	}
	if !bytes.Contains(reply, net.IPv4(203, 0, 113, 7).To4()) {
		t.Fatalf("reply lacks the upstream answer address")
	}
	select {
	case from := <-upstreamSeen:
		if from.String() == listenAddr.String() {
			t.Fatalf("forwarded query left from the loopback-bound listener socket %s", from)
		}
	case <-time.After(2 * time.Second):
		t.Fatalf("forwarded query never reached the upstream")
	}

	// 测试域 → 本地 FakeIP 应答，不经上游
	reply = exchange(t, client, listenAddr, buildDnsQuery(0x5678, testDomains[0], 1))
	if reply == nil {
		t.Fatalf("no reply for a test-domain query")
	}
	if tid := binary.BigEndian.Uint16(reply[0:2]); tid != 0x5678 {
		t.Fatalf("local reply tid = %#x, want 0x5678", tid)
	}
	select {
	case from := <-upstreamSeen:
		t.Fatalf("test-domain query was forwarded to the upstream from %s", from)
	case <-time.After(200 * time.Millisecond):
	}
}

// pending 表只丢驻留超过 ttl 的条目：上游不回包的查询不无限累积，在飞的留着。
func TestSweepPendingDropsOnlyStaleEntries(t *testing.T) {
	now := time.Now()
	client := &net.UDPAddr{IP: net.IPv4(127, 0, 0, 1), Port: 40000}
	pending := map[uint16]pendingQuery{
		0x0001: {client: client, at: now.Add(-pendingTtl - time.Second)},
		0x0002: {client: client, at: now.Add(-pendingTtl + time.Second)},
		0x0003: {client: client, at: now},
	}
	if dropped := sweepPending(pending, now); dropped != 1 {
		t.Fatalf("dropped = %d, want 1", dropped)
	}
	if _, ok := pending[0x0001]; ok {
		t.Fatalf("stale entry 0x0001 survived the sweep")
	}
	for _, tid := range []uint16{0x0002, 0x0003} {
		if _, ok := pending[tid]; !ok {
			t.Fatalf("in-flight entry %#x was dropped", tid)
		}
	}
}

// 上游地址为 nil（--upstream-dns ""）= 只答测试域。
func TestHandleDnsWithoutUpstreamAnswersTestDomainsOnly(t *testing.T) {
	listener, err := net.ListenUDP("udp4", &net.UDPAddr{IP: net.IPv4(127, 0, 0, 1)})
	if err != nil {
		t.Fatalf("dns listener: %v", err)
	}
	defer listener.Close()
	listenAddr := listener.LocalAddr().(*net.UDPAddr)
	handleDns(listener, nil, false, "127.0.0.1")

	client, err := net.ListenUDP("udp4", &net.UDPAddr{IP: net.IPv4(127, 0, 0, 1)})
	if err != nil {
		t.Fatalf("client: %v", err)
	}
	defer client.Close()

	if reply := exchange(t, client, listenAddr, buildDnsQuery(0x1111, "example.org", 1)); reply != nil {
		t.Fatalf("unexpected reply without an upstream: %v", reply)
	}
	if reply := exchange(t, client, listenAddr, buildDnsQuery(0x2222, testDomains[0], 1)); reply == nil {
		t.Fatalf("no local reply for a test-domain query")
	}
}
