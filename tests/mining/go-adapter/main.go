// Loopback-only test wiring. Validation, headers, pricing and counters come from
// the real mining package; only the entitlement sink is observable test state.
package main

import (
	"encoding/hex"
	"encoding/json"
	"flag"
	"fmt"
	"log"
	"net"
	"net/http"
	"strconv"
	"sync"
	"time"

	"github.com/OpenTollGate/tollgate-module-basic-go/mining"
)

func main() {
	empty := flag.Bool("empty", false, "start without a job")
	flag.Parse()
	job := mining.Job{ID: 42, Version: 0x20000001, Nbits: 0x207fffff, Ntime: 1700000000}
	for i := range job.PrevHash {
		job.PrevHash[i] = byte(i)
		job.MerkleRoot[i] = byte(i + 32)
	}
	store := mining.NewStore()
	if !*empty {
		store.SetJob(job)
	}
	stats := mining.NewMemoryStats()
	var mu sync.Mutex
	var credits, allotment uint64
	creditor := mining.CreditorFunc(func(client, metric string, amount uint64) error {
		mu.Lock()
		defer mu.Unlock()
		credits++
		allotment += amount
		return nil
	})
	service, err := mining.NewService(store, stats, creditor, func() mining.Settings {
		return mining.Settings{ShareDifficulty: 0.0000000004656541823901077, PricePerStep: 1, HashpriceSatsPerGhsDay: 1e9, StepMs: 60000}
	}, func(r *http.Request) (string, error) {
		host, _, err := net.SplitHostPort(r.RemoteAddr)
		return host, err
	})
	if err != nil {
		log.Fatal(err)
	}
	mux := http.NewServeMux()
	mux.HandleFunc("/mining/job", service.HandleJob)
	mux.HandleFunc("/mining/share", service.HandleShare)
	mux.HandleFunc("/mining/stats", func(w http.ResponseWriter, r *http.Request) {
		totals := stats.Totals()
		writeJSON(w, map[string]any{"proxy": map[string]any{
			"total_shares": totals.TotalShares, "total_accepted": totals.TotalAccepted,
			"total_rejected": totals.TotalRejected, "active_miners": totals.ActiveMiners,
		}})
	})
	mux.HandleFunc("/__test/credit", func(w http.ResponseWriter, r *http.Request) {
		mu.Lock()
		defer mu.Unlock()
		writeJSON(w, map[string]uint64{"credits": credits, "allotment": allotment})
	})
	mux.HandleFunc("/__test/header", func(w http.ResponseWriter, r *http.Request) {
		nonce, err := strconv.ParseUint(r.URL.Query().Get("nonce"), 10, 32)
		if err != nil {
			http.Error(w, "invalid nonce", http.StatusBadRequest)
			return
		}
		header := job.Header(uint32(nonce), job.Ntime, job.Version)
		writeJSON(w, map[string]string{"header": hex.EncodeToString(header[:])})
	})
	listener, err := net.Listen("tcp4", "127.0.0.1:0")
	if err != nil {
		log.Fatal(err)
	}
	fmt.Printf("{\"url\":\"http://%s\"}\n", listener.Addr())
	server := &http.Server{Handler: mux, ReadHeaderTimeout: 5 * time.Second}
	log.Fatal(server.Serve(listener))
}

func writeJSON(w http.ResponseWriter, value any) {
	w.Header().Set("Content-Type", "application/json")
	if err := json.NewEncoder(w).Encode(value); err != nil {
		log.Print(err)
	}
}
