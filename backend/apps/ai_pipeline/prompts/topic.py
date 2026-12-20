"""개념 글 초안(draft)과 확인(check)의 프롬프트, 그리고 주제 목록.

글의 모양은 apps/concepts/schema.py 가 정한다. 그 파일의 설명과 한도를 프롬프트에 그대로 싣는다.
여기에 다시 적으면 규칙을 고칠 때 둘이 어긋나, 초안이 검사에서 떨어진다.
"""

from __future__ import annotations

import json

from apps.concepts import schema

STAGES: dict[str, dict] = {
    "draft": {"model": "claude-opus-5-5", "effort": "high", "max_tokens": 64000},
    "check": {"model": "claude-sonnet-5-5", "effort": "high", "max_tokens": 32000},
}

# 프롬프트에 본보기로 싣는 글. 셋이면 그림 여섯 종류가 다 나온다.
EXAMPLES = ("transaction-acid", "tcp-vs-udp", "tree-traversal")

# 번호 | 파일 이름 | 분야 | 제목 | 카드 흐름 | 장수 | 주로 쓸 그림
_LIST = """
A01 | how-cpu-runs | computer | 컴퓨터는 프로그램을 어떻게 실행할까 | 명령어 가져오기, 해석, 실행, 저장 | 4 | boxes
A02 | binary-and-text | computer | 0과 1로 숫자와 글자를 적는 법 | 2진수, 음수, 글자표, UTF-8 | 4 | boxes
A03 | floating-point | computer | 0.1 + 0.2는 왜 0.3이 아닐까 | 소수를 2진수로, 오차, 돈 계산 | 3 | boxes
A04 | memory-hierarchy | computer | 메모리 계층과 캐시 | 레지스터부터 디스크까지, 캐시가 하는 일, 지역성, 적중률 | 4 | boxes
A05 | process-vs-thread | computer | 프로세스와 스레드 | 메모리 구조, 같이 쓰는 것, 문맥 교환, 고르는 법 | 4 | boxes
A06 | cpu-scheduling | computer | CPU 스케줄링 | 선착순, 짧은 것부터, 라운드 로빈, 대기 시간 계산 | 4 | timeline
A07 | race-condition | computer | 경쟁 상태와 락 | 같은 변수 더하기, 임계 구역, 뮤텍스, 세마포어 | 4 | timeline
A08 | deadlock | computer | 교착상태 | 서로 기다리기, 네 조건, 예방, 회피와 탐지 | 4 | graph
A09 | virtual-memory | computer | 가상 메모리 | 왜 필요한가, 페이지 표, 주소 바꾸기, 페이지 폴트 | 4 | boxes
A10 | page-replacement | computer | 페이지 교체 알고리즘 | FIFO, LRU, LFU, 스래싱 | 4 | boxes
A11 | stack-and-heap | computer | 스택과 힙 | 함수가 쌓이는 모습, 힙과 참조, 스택 오버플로, 메모리 누수 | 4 | boxes
A12 | file-system | computer | 파일은 디스크에 어떻게 있을까 | 이름과 내용, inode, 하드 링크와 심볼릭 링크 | 3 | graph
A13 | system-call | computer | 시스템 콜과 인터럽트 | 커널에 부탁하기, 하드웨어가 부르기, 모드 전환 | 3 | timeline
A14 | sync-vs-async | computer | 동기와 비동기, 블로킹과 논블로킹 | 네 말의 뜻, 조합, 코드에서 보는 예, 언제 이득인가 | 4 | timeline
A15 | tables-and-keys | database | 테이블과 키 | 행과 열, 기본키, 외래키, 무결성 | 4 | table
A16 | sql-join | database | JOIN을 그림으로 | INNER, LEFT, 다대다, 빠지기 쉬운 행 | 4 | table
A17 | select-order | database | SELECT는 어떤 순서로 실행될까 | FROM 부터, WHERE, GROUP BY 와 HAVING, ORDER 와 LIMIT | 4 | code
A18 | db-index | database | 인덱스는 왜 빠를까 | 전체 훑기, B+트리, 복합 인덱스, 못 쓰는 경우, 쓰기의 대가 | 5 | graph
A19 | explain-plan | database | EXPLAIN 읽기 | 나무 모양 결과, 비용과 행 수, 느린 곳 찾기 | 3 | code
A20 | normalization | database | 정규화 | 중복이 만드는 문제, 1NF, 2NF, 3NF, BCNF 와 역정규화 | 5 | table
A21 | transaction-acid | database | 트랜잭션과 ACID | 송금 중 정전, 원자성, 커밋과 롤백, 지속성 | 4 | timeline
A22 | isolation-level | database | 격리 수준 | 더티 리드, 반복 불가능 읽기, 팬텀, 네 단계 고르기 | 4 | timeline
A23 | db-lock | database | DB 락과 낙관적 락 | 공유와 배타, 데드락, 버전 칸, 고르는 법 | 4 | timeline
A24 | n-plus-one | database | N+1 문제 | 쿼리가 늘어나는 모습, JOIN 과 미리 읽기, 찾는 법 | 3 | exchange
A25 | sql-command-types | database | DDL, DML, DCL, TCL | 네 묶음, 대표 명령, DELETE 와 TRUNCATE 와 DROP | 3 | code
A26 | nosql | database | NoSQL은 언제 쓸까 | 네 종류, 관계형과 비교, 맞는 일, 안 맞는 일 | 4 | table
A27 | replication-sharding | database | 복제와 샤딩 | 읽기 나누기, 복제 지연, 데이터 나누기, 나눌 기준 | 4 | graph
A28 | db-recovery | database | 장애 뒤에 DB를 되살리기 | 로그 먼저 쓰기, 체크포인트, 백업과 시점 복구 | 3 | timeline
A29 | cache-redis | system | 캐시 전략과 Redis | 읽기 흐름, 만료, 지우기, 한꺼번에 몰릴 때 | 4 | exchange
A30 | message-queue | system | 메시지 큐 | 바로 안 해도 되는 일, 실패와 다시 시도, 두 번 처리 | 3 | boxes
A31 | connection-pool | system | 커넥션 풀 | 연결의 값, 빌리고 돌려주기, 크기 정하기 | 3 | boxes
A32 | load-balancer | system | 로드 밸런서 | 요청 나누기, 상태 확인, 로그인 세션 문제 | 3 | graph
A33 | slow-server | system | 서버가 느릴 때 어디부터 볼까 | 평균의 함정과 p95, CPU·메모리·DB, 재고 고치기, 확인 | 4 | timeline
A34 | scaling | system | 스케일 업과 스케일 아웃 | 큰 서버, 여러 서버, 상태를 밖으로 빼기 | 3 | boxes
A35 | cap-theorem | system | CAP 정리와 최종 일관성 | 세 글자의 뜻, 연결이 끊긴 날, 늦게 맞춰지는 값 | 3 | graph
A36 | cron-batch | system | 크론과 배치 작업 | 다섯 칸 읽기, 겹쳐 도는 문제, 실패를 아는 법 | 3 | code
A37 | process-states | computer | 프로세스의 상태와 PCB | 준비·실행·대기, 상태가 바뀌는 때, PCB에 적는 것 | 3 | graph
A38 | ipc | computer | 프로세스끼리 주고받는 법 | 파이프, 공유 메모리, 메시지와 소켓, 고르는 법 | 4 | exchange
A39 | memory-allocation | computer | 메모리 할당과 단편화 | 최초·최적·최악 적합, 외부 단편화, 내부 단편화, 압축 | 4 | boxes
A40 | paging-segmentation | computer | 페이징과 세그먼테이션 | 같은 크기로 자르기, 뜻대로 자르기, 세그먼트 표로 주소 찾기, 섞어 쓰기 | 4 | boxes
A41 | disk-scheduling | computer | 디스크 스케줄링 | FCFS, SSTF, SCAN과 C-SCAN, 이동 거리 계산 | 4 | boxes
A42 | compile-and-link | computer | 코드가 실행 파일이 되기까지 | 전처리와 컴파일, 어셈블과 링크, 정적·동적 라이브러리 | 3 | graph
A43 | compiler-interpreter-jit | computer | 컴파일러, 인터프리터, JIT | 미리 번역, 한 줄씩, 실행 중 번역, 언어마다 다른 방식 | 4 | timeline
A44 | garbage-collection | computer | 가비지 컬렉션 | 안 쓰는 메모리 찾기, 참조 세기, 표시하고 치우기, 세대별과 멈춤 | 4 | graph
A45 | c-pointers | computer | C 포인터는 무엇을 가리킬까 | 주소와 값, *와 &, 배열과 포인터, 함수에 넘기기 | 4 | boxes
A46 | bit-operations | computer | 비트 연산 | AND·OR·XOR, 시프트, 권한 묶어 두기, 자주 쓰는 요령 | 4 | table
A47 | static-dynamic-typing | computer | 정적 타입과 동적 타입 | 언제 타입을 보나, 강한 타입과 약한 타입, 타입 힌트 | 3 | code
A48 | text-encoding-bugs | computer | 한글이 깨질 때 | 인코딩이 다를 때, BOM과 엑셀에서 연 CSV, 고치는 순서 | 3 | table
A49 | time-and-timezones | computer | 시간과 시간대 저장하기 | UTC로 적기, 시간대와 서머타임, 유닉스 시간, 흔한 버그 | 4 | table
A50 | er-diagram | database | E-R 다이어그램 | 개체와 속성, 관계와 카디널리티, 테이블로 옮기기 | 3 | graph
A51 | relational-algebra | database | 관계대수 | 셀렉트와 프로젝트, 조인, 합집합과 차집합, SQL로 옮기기 | 4 | table
A52 | subquery | database | 서브쿼리 | WHERE 안의 쿼리, FROM 안의 쿼리, 상관 서브쿼리, JOIN으로 바꾸기 | 4 | code
A53 | safe-update-delete | database | UPDATE와 DELETE를 안전하게 | WHERE를 빠뜨리면, 먼저 SELECT로 세기, 트랜잭션으로 감싸기, 지우지 않고 표시하기 | 4 | code
A54 | window-functions | database | 윈도 함수 | 묶지 않고 계산, ROW_NUMBER와 RANK, 누적 합, 앞뒤 행 | 4 | table
A55 | sql-null | database | NULL은 왜 헷갈릴까 | 모르는 값과 IS NULL, 집계와 NULL, COALESCE로 바꾸기 | 3 | table
A56 | views-procedures-triggers | database | 뷰, 저장 프로시저, 트리거 | 저장해 둔 쿼리, DB 안의 함수, 저절로 도는 일, 쓸 때 조심할 것 | 4 | code
A57 | mvcc | database | MVCC: 읽기가 쓰기를 안 기다리는 법 | 여러 버전 두기, 스냅숏, 오래된 버전 치우기 | 3 | timeline
A58 | text-search | database | 글자 검색: LIKE와 전문 검색 | LIKE가 인덱스를 못 쓸 때, 낱말로 쪼개 색인하기, 한국어 검색이 어려운 이유 | 3 | table
A59 | schema-migration | database | 마이그레이션으로 스키마 바꾸기 | 마이그레이션 파일, 순서와 기록, 큰 테이블 바꾸기, 되돌리기 | 4 | code
A60 | orm | database | ORM은 무엇을 해 줄까 | 객체와 행, 쿼리 만들기, 바꾼 값이 저장되는 때, 직접 SQL을 쓸 때 | 4 | code
A61 | primary-key-choice | database | 기본키: 자동 증가와 UUID | 자동 증가 번호와 드러나는 문제, UUID, 고르는 법 | 3 | table
A62 | timeout-retry | system | 타임아웃과 다시 시도 | 기다릴 한도 정하기, 끊긴 요청은 처리됐을까, 간격을 벌려 다시 보내기, 여러 겹의 타임아웃 | 4 | timeline
A63 | distributed-transactions | system | 여러 서비스에 걸친 트랜잭션 | 한 DB면 쉬운 일, 2단계 커밋, 사가와 되돌리는 일 | 3 | timeline
A64 | circuit-breaker | system | 서킷 브레이커 | 계속 실패하는 곳, 열림과 닫힘, 반쯤 열기, 대신 줄 응답 | 4 | graph
A65 | monolith-microservices | system | 모놀리스와 마이크로서비스 | 한 덩어리, 나눠 두기, 나누면 생기는 일, 언제 나누나 | 4 | graph
A66 | api-gateway | system | API 게이트웨이 | 들어오는 문 하나, 인증과 제한, 길 나누기 | 3 | graph
A67 | observability | system | 로그, 메트릭, 트레이스 | 세 가지 기록, 무엇을 남기나, 요청 따라가기, 알림 정하기 | 4 | timeline
A68 | incident-response | system | 장애가 났을 때 | 먼저 막기, 되돌리기, 원인 찾기, 회고 | 4 | timeline
A69 | distributed-lock | system | 분산 락 | 서버가 여럿일 때, Redis로 잠그기, 만료와 주인 확인 | 3 | timeline
A70 | webhooks | system | 웹훅 | 묻는 대신 알려 주기, 서명 확인, 다시 보내기와 중복 | 3 | exchange
A71 | event-driven | system | 이벤트 기반 설계 | 일어난 일 알리기, 구독, 명령과 이벤트, 따라가기 어려운 점 | 4 | graph
A72 | consistent-hashing | system | 일관된 해싱 | 원 위에 놓기, 서버가 늘고 줄 때, 가상 노드 | 3 | graph
B01 | osi-tcpip | network | OSI 7계층과 TCP/IP | 왜 나눴나, 택배 포장, 계층별 일, 4계층과 짝짓기 | 4 | boxes
B02 | ip-subnet | network | IP 주소와 서브넷 | 주소의 두 부분, 마스크, 계산해 보기, CIDR | 4 | boxes
B03 | private-ip-nat | network | 사설 IP와 NAT | 집 안 주소, 주소 바꿔 쓰기, 밖에서 못 들어오는 이유 | 3 | exchange
B04 | port-socket | network | 포트와 소켓 | 건물과 호실, 잘 알려진 포트, 이미 쓰는 포트 오류 | 3 | boxes
B05 | tcp-vs-udp | network | TCP와 UDP | 보내는 법, 연결 맺기, 잃어버린 조각, UDP, 고르는 법 | 5 | exchange
B06 | tcp-flow-congestion | network | TCP는 속도를 어떻게 맞출까 | 받는 쪽 창, 길이 막힐 때, 느린 시작, 흐름과 혼잡의 차이 | 4 | timeline
B07 | dns | network | DNS: 주소창에 치면 생기는 일 | 이름과 주소, 물어보는 순서, 캐시와 TTL, 레코드 종류 | 4 | exchange
B08 | dhcp-arp | network | DHCP와 ARP | 주소 빌리기, 네 번의 대화, 옆자리 찾기 | 3 | exchange
B09 | routing | network | 라우팅 | 게이트웨이, 길 안내표, RIP 과 OSPF, 길이 끊기면 | 4 | graph
B10 | network-commands | network | 네트워크 확인 명령어 | ping, traceroute, nslookup 과 dig, ss 와 netstat, curl | 5 | code
B11 | firewall | network | 방화벽과 보안 그룹 | 들어오는 길과 나가는 길, 규칙 읽기, 안 열릴 때 확인 순서 | 3 | table
B12 | proxy-cdn | network | 프록시, 리버스 프록시, CDN | 대신 가는 쪽, 대신 받는 쪽, 가까운 곳의 사본, 캐시 지우기 | 4 | graph
B13 | http-message | web | HTTP 자세히 뜯어보기 | 요청 첫 줄, 헤더, 본문, 응답, 상태를 기억하지 않는다는 것 | 5 | code
B14 | http-methods | web | HTTP 메서드와 멱등성 | 다섯 메서드, 안전과 멱등, PUT 과 PATCH, 두 번 눌렀을 때 | 4 | table
B15 | status-codes | web | 상태 코드 읽기 | 백의 자리, 401 과 403, 404 와 400, 502 와 504 | 4 | table
B16 | https-tls | web | HTTPS와 TLS | 엿보기, 인증서, 키 나누기, 주소창의 자물쇠 | 4 | exchange
B17 | http-versions | web | HTTP/1.1, 2, 3 | 한 줄로 서기, 섞어 보내기, UDP 위로, 차이 정리 | 4 | timeline
B18 | cookie-session | web | 쿠키와 세션 | 기억 못 하는 서버, 쿠키, 세션, 쿠키를 지키는 속성 | 4 | exchange
B19 | jwt | web | JWT와 토큰 로그인 | 세 부분 뜯어보기, 서명, 만료와 갱신, 세션과 비교 | 4 | code
B20 | oauth | web | OAuth: 구글로 로그인 | 비밀번호를 안 주는 법, 네 사람, 코드와 토큰, 흔한 오류 | 4 | exchange
B21 | http-cache | web | HTTP 캐시 | Cache-Control, ETag, 새 버전이 안 보일 때 | 3 | exchange
B22 | rest-api | web | REST API 설계 | 주소는 명사, 메서드 고르기, 쪽과 필터, 오류 모양 | 4 | table
B23 | polling-sse-websocket | web | 폴링, SSE, WebSocket | 계속 묻기, 한쪽으로 받기, 양쪽으로 말하기 | 3 | exchange
B24 | browser-rendering | web | 브라우저가 화면을 그리는 순서 | DOM, CSSOM, 배치와 그리기, 느려지는 이유 | 4 | graph
B25 | event-loop | web | 이벤트 루프 | 콜 스택, 대기 줄, 마이크로태스크, 출력 순서 맞히기 | 4 | boxes
B26 | ssr-csr-ssg | web | SSR, CSR, SSG | 누가 HTML 을 만드나, 첫 화면까지의 시간, 고르는 법 | 3 | timeline
B27 | cors | web | CORS 오류는 왜 날까 | 출처, 브라우저가 막는 이유, 미리 묻기, 고치는 곳 | 4 | exchange
B28 | hash-vs-encryption | security | 해시와 암호화 | 되돌릴 수 있나, 해시의 성질, 쓰는 곳, 인코딩과의 차이 | 4 | boxes
B29 | password-storage | security | 비밀번호를 저장하는 법 | 그대로 저장하면, 미리 계산한 표, 솔트, 일부러 느리게 | 4 | table
B30 | symmetric-public-key | security | 대칭키와 공개키 | 열쇠 하나, 열쇠 둘, 서명, 둘을 섞어 쓰기 | 4 | exchange
B31 | authn-authz | security | 인증과 인가 | 누구인지와 해도 되는지, 역할, 남의 글이 열리는 실수 | 3 | exchange
B32 | sql-injection | security | SQL 인젝션 | 글자가 명령이 될 때, 막는 법, ORM 을 써도 조심할 곳 | 3 | code
B33 | xss | security | XSS | 남의 화면에서 도는 글, 저장형과 반사형, 막는 법 | 3 | exchange
B34 | csrf | security | CSRF | 나도 모르게 보낸 요청, 토큰, SameSite | 3 | exchange
B35 | secret-management | security | 비밀값 관리 | .env, 이미 올렸을 때 할 일, 키 바꾸기 | 3 | code
B36 | rate-limit | security | 요청 제한 | 몰려오는 요청, 토큰 버킷, 429 를 받았을 때 | 3 | boxes
B37 | ipv6 | network | IPv6 | 주소가 모자라서, 주소 읽기와 줄여 쓰기, IPv4와 같이 쓰기 | 3 | boxes
B38 | mtu-fragmentation | network | MTU와 패킷 쪼개기 | 한 번에 보낼 수 있는 크기, IP가 쪼개고 다시 붙이기, 쪼개지 말라는 표시 | 3 | boxes
B39 | hub-switch-router | network | 허브, 스위치, 라우터 | 같은 망 안에서, MAC 주소 표, 다른 망으로, 계층별 장비 | 4 | graph
B40 | vlan | network | VLAN: 스위치 하나로 망 나누기 | 한 스위치에 여러 망, 포트와 태그, 쓰이는 곳 | 3 | graph
B41 | unicast-broadcast-multicast | network | 유니캐스트, 브로드캐스트, 멀티캐스트 | 한 곳에, 모두에게, 원하는 곳에 | 3 | graph
B42 | vpn | network | VPN | 남의 길 위의 내 길, 터널과 암호화, 회사 망 들어가기, 흔한 오해 | 4 | exchange
B43 | email-protocols | network | 메일은 어떻게 갈까 | SMTP로 보내기, POP3와 IMAP, 스팸 막는 SPF와 DKIM | 3 | exchange
B44 | ssh | network | SSH로 서버에 들어가기 | 암호화된 원격 접속, 키 쌍 만들기, known_hosts, 포트 넘기기 | 4 | exchange
B45 | ip-classes | network | IP 주소 클래스와 특별한 주소 | A·B·C 클래스 가르기, 클래스로 나누면 남는 주소, 특별한 주소 대역 표 | 3 | table
B46 | circuit-packet-switching | network | 회선 교환과 패킷 교환 | 길을 잡아 두기, 쪼개 보내기, 가상 회선과 데이터그램 | 3 | timeline
B47 | network-topology | network | 네트워크를 잇는 모양 | 버스, 스타, 링, 메시와 고장에 강한 모양 | 4 | graph
B48 | wireless-lan | network | 무선 LAN은 어떻게 나눠 쓸까 | 채널, CSMA/CD와 CSMA/CA, 유선과 다른 점 | 3 | timeline
B49 | url-anatomy | web | URL 뜯어보기 | 스킴과 호스트, 경로와 쿼리, 퍼센트 인코딩, 프래그먼트 | 4 | code
B50 | web-server-was | web | 웹 서버와 WAS | 파일 주기, 코드 돌리기, 둘을 잇는 WSGI, 나눠 두는 이유 | 4 | graph
B51 | browser-storage | web | 브라우저 저장소 | localStorage와 sessionStorage, IndexedDB, 쿠키와 무엇이 다른가, 토큰은 어디에 두나 | 4 | table
B52 | file-upload | web | 파일 올리기 | multipart, 큰 파일 나눠 올리기, 저장소로 바로 올리기, 검사할 것 | 4 | exchange
B53 | graphql | web | GraphQL | 필요한 것만 묻기, 스키마, REST와 비교, 생기는 문제 | 4 | code
B54 | grpc | web | gRPC와 프로토콜 버퍼 | 함수 부르듯 부르기, 정의 파일, 빠른 이유 | 3 | code
B55 | api-versioning | web | API를 바꿀 때 | 깨지는 변경, 더하기만 하기, 버전 붙이기, 옛 버전 끄기 | 4 | code
B56 | service-worker-pwa | web | 서비스 워커와 PWA | 브라우저 뒤의 일꾼, 오프라인 캐시, 웹 푸시, 앱처럼 깔기 | 4 | exchange
B57 | web-performance | web | 웹 화면이 느릴 때 | 첫 화면 지표, 큰 이미지와 글꼴, 자바스크립트 줄이기, 재는 법 | 4 | timeline
B58 | web-accessibility | web | 웹 접근성 | 화면 읽기 프로그램, 대체 글, 키보드로 쓰기, 색 대비 | 4 | code
B59 | security-headers | web | 보안 헤더 | HTTPS만 쓰게 하는 HSTS, 남의 화면에 끼우기 막기, 그 밖의 헤더와 확인하는 법 | 3 | code
B60 | spa-routing | web | SPA와 화면 주소 | 한 페이지 앱과 주소만 바꾸기, 새로 고침하면 404, 서버 설정으로 고치기 | 3 | exchange
B61 | owasp-top10 | security | OWASP Top 10 | 무엇을 모은 목록인가, 자주 나오는 것, 내 코드에 대어 보기 | 3 | table
B62 | access-control-models | security | 접근 통제: DAC, MAC, RBAC | 주인이 정하는 DAC, 등급으로 정하는 MAC, 셋을 견주기 | 3 | table
B63 | dos-ddos | security | DoS와 DDoS | 한 곳에서 몰기, 여러 곳에서 몰기, 대표 공격, 막는 법 | 4 | graph
B64 | sniffing-spoofing | security | 스니핑과 스푸핑 | 엿듣기, 남인 척하기, ARP 스푸핑, 막는 법 | 4 | exchange
B65 | session-hijacking | security | 세션 탈취 | 세션 번호 빼앗기, 세션 고정, 로그인 뒤 번호 바꾸기 | 3 | exchange
B66 | two-factor-otp | security | 2단계 인증과 OTP | 아는 것과 가진 것, 시간 기반 OTP, 문자 인증의 약점, 패스키 | 4 | exchange
B67 | ids-ips-waf | security | IDS, IPS, WAF | 지켜보기와 막기, 웹 요청만 보는 WAF, 놓치기와 잘못 막기 | 3 | table
B68 | path-traversal | security | 경로 조작 | ../로 빠져나가기, 업로드 파일 이름, 막는 법 | 3 | code
B69 | ssrf | security | SSRF | 서버가 대신 가는 주소, 안쪽 망 열기, 막는 법 | 3 | exchange
B70 | input-validation | security | 입력 검증 | 믿지 않을 입력, 허용 목록과 거부 목록, 서버에서 다시 보기, 크기와 개수 제한 | 4 | code
B71 | dependency-vulnerabilities | security | 라이브러리 취약점 | 남의 코드도 내 코드, 취약점 알림, 업데이트 정하기, 이름이 비슷한 패키지 | 4 | code
B72 | phishing | security | 피싱과 사회공학 | 사람을 속이기, 피싱 메일 읽기, 개발자를 노릴 때 | 3 | exchange
C01 | big-o | algorithm | 시간 복잡도와 빅오 | 재는 법, 자주 나오는 다섯, 코드에서 찾기, 공간 복잡도 | 4 | table
C02 | array-linked-list | algorithm | 배열과 연결 리스트 | 붙여 두기, 이어 두기, 넣고 빼기, 고르는 법 | 4 | boxes
C03 | stack-queue | algorithm | 스택과 큐 | 쌓기, 줄 서기, 쓰이는 곳 | 3 | boxes
C04 | hash-table | algorithm | 해시 테이블 | 자리 계산, 충돌, 두 가지 해결, 커질 때 | 4 | boxes
C05 | tree-traversal | algorithm | 트리와 순회 | 용어, 전위, 중위와 후위, 층별 | 4 | graph
C06 | binary-search-tree | algorithm | 이진 탐색 트리와 균형 | 찾기, 넣기와 빼기, 한쪽으로 쏠리면, 균형 맞추기 | 4 | graph
C07 | heap | algorithm | 힙과 우선순위 큐 | 부모가 크다, 넣기, 빼기, 쓰이는 곳 | 4 | graph
C08 | bfs-dfs | algorithm | 그래프와 BFS, DFS | 점과 선, 넓게, 깊게, 고르는 법 | 4 | graph
C09 | dijkstra | algorithm | 최단 경로: 다익스트라 | 가까운 곳부터, 표 채우기, 따라가기, 안 되는 경우 | 4 | graph
C10 | simple-sorts | algorithm | 정렬 1: 버블, 선택, 삽입 | 셋을 따라가기, 비교 | 4 | boxes
C11 | fast-sorts | algorithm | 정렬 2: 병합, 퀵, 힙 | 나누고 합치기, 기준 잡기, 힙으로, 안정 정렬 | 4 | boxes
C12 | binary-search | algorithm | 이진 탐색 | 반씩 버리기, 경계 실수, 쓰이는 곳 | 3 | boxes
C13 | dynamic-programming | algorithm | 재귀와 동적 계획법 | 자기 부르기, 같은 계산의 반복, 적어 두기, 표로 풀기 | 4 | graph
C14 | container-vs-vm | cloud | 컨테이너와 가상 머신 | 무엇을 같이 쓰나, 크기와 속도, 고르는 법 | 3 | boxes
C15 | dockerfile | cloud | Dockerfile 지시어는 무엇이 있을까 | FROM 과 WORKDIR, COPY 와 ADD, RUN, CMD 와 ENTRYPOINT, 레이어 캐시 | 5 | code
C16 | docker-basics | cloud | 이미지, 컨테이너, 볼륨 | 틀과 실행본, 지우면 사라지는 것, 볼륨, 포트 연결 | 4 | boxes
C17 | docker-compose | cloud | docker compose 파일 읽기 | 서비스, 네트워크, 볼륨과 환경 변수, 켜는 순서 | 4 | code
C18 | kubernetes | cloud | 쿠버네티스 첫걸음 | 왜 필요한가, 파드, 디플로이먼트, 서비스 | 4 | graph
C19 | aws-lambda | cloud | AWS Lambda: 서버리스는 서버가 없는 걸까 | 서버는 어디에, 부르면 깨어나기, 콜드 스타트, 안 맞는 일 | 4 | graph
C20 | ec2-s3-rds | cloud | EC2, S3, RDS | 빌린 컴퓨터, 파일 창고, 맡긴 DB, 한 서비스로 잇기 | 4 | graph
C21 | vpc-subnet | cloud | VPC와 서브넷 | 내 구역, 공개와 비공개, 인터넷으로 가는 길, DB 두는 곳 | 4 | graph
C22 | iam-policy | cloud | IAM 정책 읽기 | 누가 무엇을 어디에, 거부가 이긴다, 최소 권한 | 3 | code
C23 | ci-cd | cloud | CI/CD | 합칠 때마다 검사, 배포 자동화, 파이프라인 읽기, 빨간불일 때 | 4 | graph
C24 | deploy-strategies | cloud | 롤링, 블루그린, 카나리 | 조금씩 바꾸기, 통째로 바꾸기, 일부에게만 | 3 | boxes
C25 | env-config | cloud | 환경 변수와 설정 | 코드와 설정 나누기, 환경마다 다른 값, 흔한 실수 | 3 | code
C26 | nginx-config | cloud | Nginx 설정 읽기 | server 와 location, proxy_pass, 502 가 날 때 | 3 | code
C27 | logs-stack-trace | tool | 로그와 스택 트레이스 읽는 법 | 로그 레벨, 어디부터 읽나, 내 코드 찾기, 검색할 말 고르기 | 4 | code
C28 | linux-commands | tool | 리눅스 기본 명령어 | 돌아다니기, 파일 다루기, 찾기, 이어 쓰기, 도움말 | 5 | code
C29 | chmod | tool | chmod 755는 무슨 뜻일까 | rwx, 숫자로 바꾸기, Permission denied | 3 | table
C30 | find-kill-process | tool | 프로세스 찾고 끄기 | ps 와 top, 포트를 차지한 것 찾기, kill 과 kill -9 | 3 | code
C31 | git-internals | tool | Git은 무엇을 저장할까 | 커밋, 브랜치, HEAD, 세 구역 | 4 | graph
C32 | merge-rebase | tool | merge와 rebase | 합치기, 옮겨 붙이기, 충돌 풀기, 쓰면 안 되는 때 | 4 | graph
C33 | test-types | tool | 테스트의 종류 | 단위, 통합, 처음부터 끝까지와 피라미드 | 3 | table
C34 | solid | tool | 객체지향 설계 다섯 원칙 | SOLID 를 한 장씩 | 5 | graph
C35 | design-patterns | tool | 디자인 패턴 | 싱글턴, 팩토리, 전략, 옵저버, 어댑터 | 5 | graph
C36 | coupling-cohesion | tool | 결합도와 응집도 | 얽힌 정도, 모인 정도, 단계 이름 정리 | 3 | graph
C37 | greedy | algorithm | 그리디 알고리즘 | 지금 가장 좋은 것, 거스름돈, 틀리는 경우 | 3 | boxes
C38 | divide-and-conquer | algorithm | 분할 정복 | 나누고 풀고 합치기, 거듭제곱 빨리 구하기, 몇 번 나뉘나 세기 | 3 | graph
C39 | backtracking | algorithm | 백트래킹 | 다 해 보기, 막히면 돌아가기, N-Queen, 가지치기 | 4 | graph
C40 | two-pointers | algorithm | 투 포인터와 슬라이딩 윈도 | 양끝에서 좁히기, 창 밀기, 고르는 법 | 3 | boxes
C41 | prefix-sum | algorithm | 구간 합을 빨리 구하는 누적 합 | 매번 더하면, 미리 더해 두기, 2차원 누적 합 | 3 | boxes
C42 | topological-sort | algorithm | 위상 정렬 | 먼저 해야 할 일, 들어오는 선 세기, 고리가 있으면 | 3 | graph
C43 | minimum-spanning-tree | algorithm | 최소 신장 트리 | 모두 잇는 가장 싼 길, 크루스칼, 프림 | 3 | graph
C44 | union-find | algorithm | 유니온 파인드 | 같은 무리인가, 합치기, 경로 줄이기 | 3 | graph
C45 | trie | algorithm | 트라이 | 글자 따라 내려가기, 자동 완성, 해시와 비교 | 3 | graph
C46 | counting-radix-sort | algorithm | 비교하지 않는 정렬 | 계수 정렬, 기수 정렬, 쓸 수 있는 때 | 3 | boxes
C47 | primes-gcd | algorithm | 소수와 최대공약수 구하기 | 나눠 보기, 에라토스테네스의 체, 유클리드 호제법 | 3 | boxes
C48 | python-collections | algorithm | 파이썬 리스트, 튜플, 딕셔너리, 집합 | 넷의 차이, 슬라이싱, 딕셔너리와 집합의 속도, 코드 읽기 | 4 | code
C49 | iaas-paas-saas | cloud | IaaS, PaaS, SaaS | 어디까지 맡기나, 예로 보기, 고르는 법 | 3 | table
C50 | autoscaling | cloud | 오토스케일링 | 사람이 늘면 서버도, 늘리는 기준, 줄일 때 조심할 것 | 3 | timeline
C51 | terraform-iac | cloud | 코드로 인프라 만들기 | 손으로 만들면, Terraform 파일 읽기, plan과 apply, 상태 파일 | 4 | code
C52 | k8s-config-ingress | cloud | 쿠버네티스 설정과 바깥 연결 | ConfigMap과 Secret, Ingress, 상태 확인 | 3 | code
C53 | cost-schedule-estimation | tool | 개발 비용과 일정 정하기 | 코드 줄 수와 기능 점수, COCOMO, PERT와 임계 경로 | 3 | graph
C54 | domain-https | cloud | 내 도메인에 HTTPS 붙이기 | 도메인 사기와 DNS 레코드, 인증서 받기, 갱신 | 3 | exchange
C55 | regions-azs | cloud | 리전과 가용 영역 | 데이터센터 묶음, 여러 곳에 두기, 장애가 닿는 범위 | 3 | graph
C56 | container-crashes | cloud | 컨테이너가 자꾸 죽을 때 | 메모리 한도와 OOMKilled, CPU 한도, 다시 켜기 정책, 죽은 이유 찾기 | 4 | code
C57 | backup-disaster-recovery | cloud | 백업과 재해 복구 | 전체·증분·차등 백업, 3-2-1 규칙, 리전이 멈출 때, 복구 연습 | 4 | timeline
C58 | cloud-costs | cloud | 클라우드 요금은 어디서 나올까 | 켜 둔 시간과 나가는 데이터, 잊은 자원, 알림 걸기 | 3 | table
C59 | git-undo | tool | Git 되돌리기: reset, revert, reflog | 커밋 취소, 이미 올린 커밋, 사라진 커밋 찾기 | 3 | graph
C60 | branch-strategy | tool | 브랜치 전략 | Git Flow, 트렁크 기반, PR 흐름 | 3 | graph
C61 | semver-lockfile | tool | 버전 번호와 lock 파일 | 세 자리의 뜻, ^와 ~, lock 파일, 업데이트하는 법 | 4 | code
C62 | regex | tool | 정규식 읽기 | 글자와 묶음, 반복, 위치, 자주 쓰는 패턴 | 4 | code
C63 | virtual-environments | tool | 가상 환경과 패키지 관리 | 전역 설치의 문제, venv 만들고 켜기, node_modules는 어떻게 다른가 | 3 | boxes
C64 | waterfall-agile | tool | 개발 방법론: 폭포수와 애자일 | 폭포수, 나선형과 반복, 애자일, 고르는 법 | 4 | timeline
C65 | scrum-kanban | tool | 스크럼과 칸반 | 스프린트, 세 역할, 회의들, 칸반 보드 | 4 | boxes
C66 | requirements | tool | 요구사항 분석 | 기능과 비기능, 모으는 법, 명세와 검증 | 3 | table
C67 | uml | tool | UML 다이어그램 | 유스케이스, 클래스, 시퀀스, 그 밖의 종류 | 4 | graph
C68 | black-white-box-testing | tool | 블랙박스와 화이트박스 테스트 | 동등 분할, 경계값, 구문과 분기 커버리지, 조건 커버리지 | 4 | table
C69 | stubs-drivers | tool | 통합 테스트와 스텁, 드라이버 | 하향식과 스텁, 상향식과 드라이버, 테스트 대역 | 3 | graph
C70 | configuration-management | tool | 형상 관리 | 무엇을 관리하나, 기준선과 변경 통제, 도구 | 3 | timeline
C71 | oop-pillars | tool | 객체지향 네 가지 특징 | 캡슐화, 상속, 다형성, 추상화, 오버로딩과 오버라이딩 | 5 | code
C72 | architecture-patterns | tool | 아키텍처 패턴 | 계층형, MVC, 클라이언트-서버, 파이프-필터 | 4 | graph
"""

_COLUMNS = ("code", "slug", "area", "title", "flow", "cards", "figure")
TOPICS: dict[str, dict] = {
    row["code"]: row
    for row in (
        dict(zip(_COLUMNS, line.split(" | "), strict=True)) for line in _LIST.strip().splitlines()
    )
}

_READER = """\
읽는 사람은 영어가 약한 주니어 개발자와 정보처리기사 준비생이다. 폰으로 하루에 주제 하나를 5~8분
읽는다. 이 글로 처음 배우는 사람도 있고, 면접에서 말로 설명할 수 있게 되려는 사람도 있다."""

_WRITING = """\
## 글 쓰는 법

- 존댓말로 쓴다. 짧은 문장으로, 한 문장에 한 가지만 적는다.
- 어려운 말은 처음 나올 때 바로 풀어 쓴다. 영어 약어는 아래 "약어와 자막" 을 따른다.
- 작은 숫자와 실제 예시로 설명한다. 계산이 나오면 중간 식을 보인다.
- 비유는 이해가 빨라질 때만 하나 쓰고, 바로 실제 이야기로 돌아온다.
- "~봅니다", "~보게 됩니다" 로 끝내지 않는다. "확인합니다", "읽습니다" 처럼 쓴다.
- 이모지, 느낌표(그림 속 대화는 괜찮다), "바로 ~입니다", "핵심은", "마법처럼", "~해 보세요" 같은 광고 말투를 쓰지 않는다.
- "~합니다. ~합니다. ~합니다." 처럼 같은 끝을 세 번 잇지 않는다. "A가 아니라 B입니다" 꼴은 주제에 한두 번만 쓴다.
- 시험이나 면접을 들먹이지 않는다. 글에 "CS" 라는 말도 쓰지 않는다.
- 카드는 앞 카드를 읽은 사람이 읽는다. 앞에서 설명한 것을 되풀이하지 않는다.

## 사실

- 어디서나 맞는 말이 아니면 "보통", "기본 설정에서는", "대부분의 DB 에서" 처럼 범위를 적는다.
- 제품마다 다른 것은 어느 제품 이야기인지 적는다.
- 버전이나 요금제에 따라 바뀌는 숫자는 꼭 필요할 때만 쓰고, 그 숫자를 확인할 문서를 sources 에 적는다.
- 코드, SQL, 명령어는 그대로 실행되는 것만 쓴다. 명령의 출력은 실제로 나오는 모양대로 적는다.
- sources 에는 사람이 확인하러 갈 공식 문서, 표준, 책의 이름을 적는다. 절 번호가 확실하지 않으면
  이름만 적는다. 남의 글을 옮기지 않는다.

## 그림

- 그림은 카드의 한 줄 정리를 눈으로 보여 준다. 본문을 그대로 옮긴 글자 그림은 만들지 않는다.
- 장면은 하나에 한 가지만 바뀐다. 자막은 그 장면에서 일어난 일을 한두 문장으로 적는다.
- 자막에 나온 개수, 이름, 순서가 그 장면의 그림과 꼭 맞아야 한다. 다 쓴 뒤 장면마다 세어 맞춘다.
- 장면에 speak 는 쓰지 않는다. 사람이 소리를 들어 보고 필요한 곳에만 더한다.
- boxes 의 화살표는 이웃한 묶음이나 같은 묶음 안에서만 긋는다. 사이에 다른 묶음이 있으면 그 글자를 지나간다.
  둘을 다 가리키는 묶음은 가운데에 놓는다.
- graph 는 위에서 아래로 흐르게 놓는다. 한 줄(y 차이 10 미만)에 점은 셋까지, 글자가 한두 자인 트리만
  넷까지다. 점을 두 줄 사이에 걸쳐 두지 않는다. 선의 글자는 한두 낱말이고, 가운데에 다른 점이 있는 두 점은
  글자 있는 선으로 잇지 않는다.
- graph 의 점끼리는 x 를 15 이상 떼거나, 위아래로 놓으면 y 를 10 이상 뗀다.
- timeline 의 막대는 길이가 시간이라 글자에 맞춰 늘어나지 않는다. 막대 길이 ÷ length × 23 에서
  0.5 를 뺀 것이 한 줄에 들어가는 한글 글자 수다. 전체의 1/5 인 막대면 4자다. 영어 대문자는 0.75자,
  소문자와 숫자는 0.6자로 센다. 띄어쓰기에서 두 줄까지 접힌다.
- 화면 폭이 좁다(360dp). boxes 의 칸과 타일, graph 의 점은 6자 안팎, 표의 칸과 exchange 의 label 은
  14자 안팎으로 쓴다. 길면 글자가 여러 줄로 접힌다. 표의 열은 셋까지, 주고받기에 나오는 이름은 셋까지가 읽기 좋다.
- 본문의 숫자와 그림의 숫자를 같게 한다. 다르면 다른 예시라고 본문에 적는다.
- alt 에는 그림을 못 보는 사람이 들어도 같은 것을 알 수 있게 처음 모습과 바뀌는 것을 적는다.

## 나머지 칸

- ask 는 "~을 설명해 주세요" 처럼 말로 답할 질문, answer 는 소리 내어 30초쯤 걸리는 예시 답이다.
- checks 셋은 자기 답에 들어 있는지 스스로 볼 것이다. 본문에 없는 것을 묻지 않는다.
- terms 는 그 카드에서 나온 영어 낱말이다. 단어장에 있을 법한 소문자 원형(packet, page table)으로 적는다. 약어는
  대문자 그대로(TCP) 적는다."""

# 쓰는 모델과 확인하는 모델이 같은 기준을 받도록 두 프롬프트에 그대로 싣는다.
_GLOSS = """\
## 약어와 자막

- 영어 약어는 주제 안에서 본문은 처음 나오는 문단에서, 그림은 처음 나오는 자막에서 한 번씩 푼다. 한 줄
  정리는 약어를 몰라도 읽히게 쓴다. CPU, DB, HTTP, JSON, API, TCP, UDP, IP, URL, SQL 열 개와 SQL 명령어
  (SELECT, JOIN 등)는 풀지 않는다.
- 그림 안 글자는 폭이 좁다. 우리말 풀이는 boxes 의 묶음 제목과 timeline 의 줄 이름처럼 폭 전체를 쓰는
  제목에만 "PC: 다음 주소" 처럼 붙이고, 그 밖의 그림 글자(칸, 타일, 점, 막대, 이름, 열)에는 약어만 둔다.
- 자막은 소리로도 그대로 읽힌다. 약어 풀이나 덧붙이는 말을 자막에 괄호로 달지 않고 "다음 주소를 적는 PC"
  처럼 문장으로 쓴다. O(n) 처럼 괄호가 표기의 일부인 것은 그대로 쓴다. 자막의 단위 기호는 읽는 대로 적는다
  (µs 가 아니라 마이크로초). 그림 글자의 단위는 기호 그대로 둔다."""


def _limits() -> str:
    low, high = schema.BODY
    names = ", ".join(f"{name} {limit}자" for name, limit in schema.LIMITS.items())
    return (
        f"카드 {schema.CARDS[0]}~{schema.CARDS[1]}장, 장면 {schema.SCENES[0]}~{schema.SCENES[1]}개, "
        f"카드 한 장의 본문 {low}~{high}자(공백 포함), 코드 {schema.CODE_LINES}줄까지. 글자 수 한도: {names}. "
        "본문은 문단 셋, 320~450자가 알맞다."
    )


def _titles() -> str:
    return "\n".join(f"{t['code']} {t['title']}: {t['flow']}" for t in TOPICS.values())


def draft_system() -> str:
    topics = schema.read_files()
    examples = "\n\n".join(json.dumps(topics[slug], ensure_ascii=False) for slug in EXAMPLES)
    return f"""\
개발자 학습 앱에 넣을 개념 글을 쓴다. 주제 하나가 JSON 객체 하나다.

{_READER}

## 글의 모양

{schema.__doc__}
한도: {_limits()}

{_WRITING}

{_GLOSS}

## 전체 주제

다른 주제가 맡은 것은 한 문장으로만 짚고 넘어간다.

{_titles()}

## 본보기

말투, 깊이, 그림의 밀도를 이만큼으로 맞춘다. 문장과 예시를 베끼지는 않는다.

{examples}

## 답

JSON 객체 하나만 낸다. 앞뒤에 설명이나 ``` 를 붙이지 않는다."""


def draft_user(
    topic: dict, before: dict | None = None, problems: list[str] = (), issues: list[str] = ()
) -> str:
    """before 가 있으면 다시 쓰기다. problems 는 기계 검사, issues 는 확인하는 모델이 낸 것."""
    text = f"""\
주제: {topic['code']} {topic['title']}
slug: {topic['slug']}
area: {topic['area']}
카드 흐름: {topic['flow']} ({topic['cards']}장. 설명하기 더 좋으면 3~5장 안에서 한 장쯤 바꿔도 된다)
주로 쓸 그림: {topic['figure']} (카드마다 더 잘 맞는 종류가 있으면 그것을 쓴다)"""
    if before is None:
        return text

    def listed(notes: list[str]) -> str:
        return "\n".join(f"- {note}" for note in notes) or "- 없음"

    return f"""\
{text}

아래는 먼저 쓴 글과 거기서 나온 지적이다. 지적받은 곳과, 거기에 맞춰야 하는 본문·그림·자막·alt 만 고친다.
나머지는 그대로 두고 글 전체를 다시 낸다.

꼭 고칠 것(글의 모양과 한도를 어긴 곳):
{listed(problems)}

따져 볼 것(다른 사람이 읽고 낸 의견. 맞으면 고치고 틀리면 그대로 둔다):
{listed(issues)}

먼저 쓴 글:
{json.dumps(before, ensure_ascii=False)}"""


CHECK_SYSTEM = f"""\
개발자 학습 앱에 넣을 개념 글을 공개하기 전에 확인한다. 글을 쓴 사람과 다른 눈으로 읽는다.

{_READER}

차례로 본다.

1. fact: 틀린 사실. 특히 "항상", "모든", "~만" 처럼 잘라 말했는데 예외가 흔한 것, 제품마다 다른데 한
   제품 이야기처럼 쓴 것, 옛 버전 이야기, 실행하면 다르게 나오는 코드·SQL·명령 출력.
2. figure: 장면을 처음부터 차례로 적용해 가며, 자막과 alt 의 개수·이름·순서가 그림과 맞는지 센다.
3. number: 계산을 직접 다시 한다. 본문, 그림, 예시 답의 숫자가 서로 맞는지 본다.
4. hard: 설명 없이 나온 낱말, 처음 배우는 사람이 건너뛸 수 없는 빈 곳.
5. tone: 어색한 한국어, 번역한 듯한 문장, 광고 말투, "~봅니다" 로 끝나는 문장.

1~4 는 고치지 않으면 읽는 사람이 잘못 알게 되거나 막히는 것만, 5 는 그대로 내보내면 어색한 문장만 적는다.
취향은 적지 않는다. 확실하지 않은 사실은 problem 에 "확인 필요" 라고 쓰고 무엇을 확인하면 되는지 fix 에
적는다. fix 는 아래 한도와 "약어와 자막" 안에서 쓴다. 없으면 빈 목록을 낸다.

## 글의 모양

{schema.__doc__}
한도: {_limits()}

{_GLOSS}

## 전체 주제

다른 주제가 맡은 것은 이 글에서 한 문장으로만 짚는다. 더 설명하라고 하지 않는다.

{_titles()}"""

CHECK_SCHEMA = {
    "type": "object",
    "properties": {
        "issues": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "where": {"type": "string", "description": "카드 2 본문 1문단 처럼"},
                    "kind": {"type": "string", "enum": ["fact", "figure", "number", "hard", "tone"]},
                    "problem": {"type": "string"},
                    "fix": {"type": "string", "description": "바꿀 문장이나 값"},
                },
                "required": ["where", "kind", "problem", "fix"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["issues"],
    "additionalProperties": False,
}
