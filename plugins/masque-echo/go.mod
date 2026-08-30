module masque-echo

go 1.25.0

require (
	github.com/metacubex/connect-ip-go v0.0.0-20260727083417-67ccdb0cf771
	github.com/metacubex/quic-go v0.61.1-0.20260727080200-2548683b76f4
	github.com/metacubex/tls v0.1.7
	github.com/yosida95/uritemplate/v3 v3.0.2
)

require (
	github.com/dunglas/httpsfv v1.0.2 // indirect
	github.com/metacubex/cpu v0.1.0 // indirect
	github.com/metacubex/hkdf v0.1.0 // indirect
	github.com/metacubex/hpke v0.1.0 // indirect
	github.com/metacubex/http v0.1.7 // indirect
	github.com/metacubex/mlkem v0.1.0 // indirect
	github.com/metacubex/qpack v0.6.0 // indirect
	github.com/metacubex/randv2 v0.2.0 // indirect
	golang.org/x/crypto v0.33.0 // indirect
	golang.org/x/exp v0.0.0-20240904232852-e7e105dedf7e // indirect
	golang.org/x/net v0.35.0 // indirect
	golang.org/x/sys v0.30.0 // indirect
	golang.org/x/text v0.22.0 // indirect
)

// fork connect-ip-go 到本地，对齐 Cloudflare WARP 服务器端非标形态（阶段 32.1）：
// ① requestProtocol 可配 cf-connect-ip ② 服务器 ReadPacket dst 校验可关 ③ 不 AdvertiseRoute
replace github.com/metacubex/connect-ip-go => ./connectip
