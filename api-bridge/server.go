// API Bridge Server — zero-dependency JSON task router for picoclaw.
// Extensible: add handlers to the taskRegistry map.
package main

import (
	"encoding/json"
	"fmt"
	"log"
	"net/http"
	"os"
	"os/exec"
	"strings"
	"sync"
	"time"
)

// ── Types ─────────────────────────────────────────────────

type TaskRequest struct {
	Task         string   `json:"task"`
	Input        map[string]any `json:"input"`
	Tools        []string `json:"tools"`
	OutputSchema map[string]any `json:"output_schema,omitempty"`
	Instructions []string `json:"instructions"`
}

type TaskResponse struct {
	Task       string         `json:"task"`
	Result     map[string]any `json:"result"`
	ElapsedMs  float64        `json:"elapsed_ms"`
}

type HealthResponse struct {
	Status         string   `json:"status"`
	Service        string   `json:"service"`
	Version        string   `json:"version"`
	Time           string   `json:"time"`
	AvailableTasks []string `json:"available_tasks"`
}

// ── Task Registry ─────────────────────────────────────────

type TaskHandler func(req TaskRequest) map[string]any

var taskRegistry = map[string]TaskHandler{
	"calendar_news_collect":       handleCalendarNewsCollect,
	"calendar_summary_generate":   handleCalendarSummaryGenerate,
}

func taskList() []string {
	keys := make([]string, 0, len(taskRegistry))
	for k := range taskRegistry {
		keys = append(keys, k)
	}
	return keys
}

// ── Helpers ───────────────────────────────────────────────

func runCmd(cmd string, timeout time.Duration) (string, string, int) {
	ctx := exec.Command("sh", "-c", cmd)
	ctx.Env = os.Environ()
	var outBuf, errBuf strings.Builder
	ctx.Stdout = &outBuf
	ctx.Stderr = &errBuf

	done := make(chan error, 1)
	go func() { done <- ctx.Run() }()

	select {
	case err := <-done:
		rc := 0
		if err != nil {
			if ex, ok := err.(*exec.ExitError); ok {
				rc = ex.ExitCode()
			} else {
				rc = -1
			}
		}
		return strings.TrimSpace(outBuf.String()), strings.TrimSpace(errBuf.String()), rc
	case <-time.After(timeout):
		ctx.Process.Kill()
		return "", "timeout", -1
	}
}

func nowStr() string {
	return time.Now().In(time.FixedZone("CST", 8*3600)).Format("2006-01-02 15:04:05")
}

func monthCN() string {
	t := time.Now().In(time.FixedZone("CST", 8*3600))
	return fmt.Sprintf("%d年%d月", t.Year(), t.Month())
}

func searchDuckDuckGo(query string) string {
	cmd := fmt.Sprintf(`curl -s "https://api.duckduckgo.com/?q=%s&format=json" 2>/dev/null | python3 -c "
import sys,json
d=json.load(sys.stdin)
for r in d.get('RelatedTopics',[]):
    print(r.get('Text',''))
" 2>/dev/null`, query)
	out, _, _ := runCmd(cmd, 20*time.Second)
	return out
}

// ── Handler: Calendar News Collect ────────────────────────

func handleCalendarNewsCollect(req TaskRequest) map[string]any {
	month := monthCN()
	sections := []map[string]any{}

	queries := []string{
		fmt.Sprintf("%s A股 财经日历 重大事件", month),
		fmt.Sprintf("%s 新股申购 日历 IPO", month),
		fmt.Sprintf("%s 财报披露 业绩预告 时间表", month),
		fmt.Sprintf("%s 央行 货币政策 LPR 会议", month),
	}

	var mu sync.Mutex
	var wg sync.WaitGroup

	for _, q := range queries {
		wg.Add(1)
		go func(query string) {
			defer wg.Done()
			result := searchDuckDuckGo(query)
			if result != "" {
				mu.Lock()
				sections = append(sections, map[string]any{
					"query":  query,
					"results": truncate(result, 1500),
					"source": "web_search",
				})
				mu.Unlock()
			}
		}(q)
	}
	wg.Wait()

	summary := fmt.Sprintf("已采集 %d 个来源的 %s 财经日历数据", len(sections), month)
	if len(sections) == 0 {
		summary = fmt.Sprintf("未获取到 %s 财经日历数据，请检查网络连接", month)
	}

	return map[string]any{
		"summary":      summary,
		"month":        month,
		"collected_at": nowStr(),
		"source_count": len(sections),
		"sections":     sections,
	}
}

// ── Handler: Calendar Summary Generate ────────────────────

func handleCalendarSummaryGenerate(req TaskRequest) map[string]any {
	month := monthCN()
	sections := []map[string]any{}
	totalEvents := 0

	categories := map[string][]string{
		"宏观数据发布": {
			fmt.Sprintf("%s CPI PPI 发布", month),
			fmt.Sprintf("%s PMI 制造业指数", month),
			fmt.Sprintf("%s 社融 M2 货币数据", month),
		},
		"央行政策": {
			fmt.Sprintf("%s LPR 贷款市场报价利率", month),
			fmt.Sprintf("%s MLF 中期借贷便利", month),
		},
		"上市公司财报": {
			fmt.Sprintf("%s A股 业绩预告 披露", month),
			fmt.Sprintf("%s 年报 披露 截止", month),
		},
		"IPO与融资": {
			fmt.Sprintf("%s 新股申购 日历", month),
		},
		"国际事件": {
			fmt.Sprintf("%s 美联储 FOMC 会议", month),
			fmt.Sprintf("%s 美国 CPI 非农 就业", month),
		},
		"分红除权": {
			fmt.Sprintf("%s 上市公司 分红 除权", month),
		},
	}

	var mu sync.Mutex
	var wg sync.WaitGroup

	for cat, queries := range categories {
		wg.Add(1)
		go func(catName string, qs []string) {
			defer wg.Done()
			events := []map[string]any{}
			for _, q := range qs {
				snippet := searchDuckDuckGo(q)
				if snippet != "" {
					events = append(events, map[string]any{
						"keyword": q,
						"snippet": truncate(snippet, 500),
					})
				}
			}
			if len(events) > 0 {
				mu.Lock()
				sections = append(sections, map[string]any{
					"category": catName,
					"events":   events,
					"count":    len(events),
				})
				totalEvents += len(events)
				mu.Unlock()
			}
		}(cat, queries)
	}
	wg.Wait()

	// Build markdown report
	var md strings.Builder
	md.WriteString(fmt.Sprintf("# 📅 %s 财经日历摘要\n\n", month))
	md.WriteString(fmt.Sprintf("> 生成时间: %s\n\n", nowStr()))
	md.WriteString("## 📊 概览\n\n| 类别 | 事件数 |\n|------|--------|\n")
	for _, s := range sections {
		md.WriteString(fmt.Sprintf("| %s | %v |\n", s["category"], s["count"]))
	}
	md.WriteString(fmt.Sprintf("| **合计** | **%d** |\n\n", totalEvents))
	md.WriteString("## 📋 分类详情\n\n")
	for _, s := range sections {
		md.WriteString(fmt.Sprintf("### %s\n", s["category"]))
		for _, e := range s["events"].([]map[string]any) {
			md.WriteString(fmt.Sprintf("- **%s**: %s\n", e["keyword"], e["snippet"]))
		}
		md.WriteString("\n")
	}

	reportMD := md.String()

	// Save report
	reportPath := fmt.Sprintf("/root/.picoclaw/workspace/财经日历_%s.md", month)
	os.WriteFile(reportPath, []byte(reportMD), 0644)

	return map[string]any{
		"summary":          fmt.Sprintf("已生成 %s 财经日历摘要报告，覆盖 %d 个类别共 %d 个事件", month, len(sections), totalEvents),
		"month":            month,
		"generated_at":     nowStr(),
		"categories_count": len(sections),
		"total_events":     totalEvents,
		"report_path":      reportPath,
		"report_markdown":  reportMD,
		"sections":         sections,
	}
}

// ── Helpers ───────────────────────────────────────────────

func truncate(s string, maxLen int) string {
	if len(s) > maxLen {
		return s[:maxLen] + "..."
	}
	return s
}

func jsonResp(w http.ResponseWriter, status int, data any) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.WriteHeader(status)
	json.NewEncoder(w).Encode(data)
}

// ── HTTP Handlers ─────────────────────────────────────────

func handleHealth(w http.ResponseWriter, r *http.Request) {
	jsonResp(w, 200, HealthResponse{
		Status:         "ok",
		Service:        "picoclaw-api-bridge",
		Version:        "1.0.0",
		Time:           nowStr(),
		AvailableTasks: taskList(),
	})
}

func handleTasks(w http.ResponseWriter, r *http.Request) {
	jsonResp(w, 200, map[string]any{
		"tasks": taskList(),
		"count": len(taskRegistry),
	})
}

func handleTask(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost {
		jsonResp(w, 405, map[string]string{"error": "POST required"})
		return
	}

	var req TaskRequest
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		jsonResp(w, 400, map[string]string{"error": fmt.Sprintf("invalid JSON: %v", err)})
		return
	}

	handler, ok := taskRegistry[req.Task]
	if !ok {
		jsonResp(w, 404, map[string]any{
			"error":     fmt.Sprintf("unknown task '%s'", req.Task),
			"available": taskList(),
		})
		return
	}

	t0 := time.Now()
	result := handler(req)
	elapsed := time.Since(t0).Seconds() * 1000

	jsonResp(w, 200, TaskResponse{
		Task:      req.Task,
		Result:    result,
		ElapsedMs: elapsed,
	})
}

// ── CORS Middleware ───────────────────────────────────────

func corsMiddleware(next http.HandlerFunc) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Access-Control-Allow-Origin", "*")
		w.Header().Set("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
		w.Header().Set("Access-Control-Allow-Headers", "Content-Type")
		if r.Method == "OPTIONS" {
			w.WriteHeader(204)
			return
		}
		next(w, r)
	}
}

// ── Main ─────────────────────────────────────────────────

func main() {
	mux := http.NewServeMux()
	mux.HandleFunc("/health", corsMiddleware(handleHealth))
	mux.HandleFunc("/tasks", corsMiddleware(handleTasks))
	mux.HandleFunc("/task", corsMiddleware(handleTask))

	port := os.Getenv("API_BRIDGE_PORT")
	if port == "" {
		port = "8765"
	}

	log.Printf("🚀 Picoclaw API Bridge starting on :%s", port)
	log.Printf("   GET  http://localhost:%s/health", port)
	log.Printf("   GET  http://localhost:%s/tasks", port)
	log.Printf("   POST http://localhost:%s/task", port)
	log.Printf("   Tasks: %v", taskList())

	if err := http.ListenAndServe(":"+port, mux); err != nil {
		log.Fatalf("Server failed: %v", err)
	}
}
