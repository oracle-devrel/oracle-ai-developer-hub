package oracle

import (
	"errors"
	"strings"
	"testing"

	"github.com/DATA-DOG/go-sqlmock"
)

// When the in-database ONNX model is not loaded, VECTOR_EMBEDDING() fails.
// Remember must still store the memory (NULL embedding), not lose it.
func TestMemoryStore_RememberFallsBackWithoutEmbedding(t *testing.T) {
	db, mock, err := sqlmock.New(sqlmock.QueryMatcherOption(sqlmock.QueryMatcherRegexp))
	if err != nil {
		t.Fatalf("failed to create sqlmock: %v", err)
	}
	emb, err := NewEmbeddingService(db, "ALL_MINILM_L12_V2")
	if err != nil {
		t.Fatalf("NewEmbeddingService failed: %v", err)
	}
	store := NewMemoryStore(db, "test-agent", emb)

	// deduplicateMemory: exact-match and semantic checks find nothing.
	mock.ExpectQuery("SELECT memory_id, importance FROM PICO_MEMORIES").
		WillReturnError(errors.New("sql: no rows in result set"))
	mock.ExpectQuery("VECTOR_DISTANCE").
		WillReturnError(errors.New("ORA-00904: ALL_MINILM_L12_V2 invalid identifier"))
	// ONNX insert fails because the model is not loaded...
	mock.ExpectExec("INSERT INTO PICO_MEMORIES").
		WillReturnError(errors.New("ORA-00904: ALL_MINILM_L12_V2 invalid identifier"))
	// ...so the fallback insert without an embedding must run.
	mock.ExpectExec("INSERT INTO PICO_MEMORIES").
		WithArgs(sqlmock.AnyArg(), "test-agent", "Remember this", 0.9, "fact").
		WillReturnResult(sqlmock.NewResult(0, 1))

	memID, err := store.Remember("Remember this", 0.9, "fact")
	if err != nil {
		t.Fatalf("Remember should fall back, got error: %v", err)
	}
	if memID == "" {
		t.Error("Remember returned empty memory ID")
	}
	if err := mock.ExpectationsWereMet(); err != nil {
		t.Errorf("unfulfilled expectations: %v", err)
	}
}

// ORA-40284 is the fresh Oracle AI Database Free error when the configured
// ONNX model does not exist; Remember must fall back on it too.
func TestMemoryStore_RememberFallsBackOnORA40284(t *testing.T) {
	db, mock, err := sqlmock.New(sqlmock.QueryMatcherOption(sqlmock.QueryMatcherRegexp))
	if err != nil {
		t.Fatalf("failed to create sqlmock: %v", err)
	}
	emb, err := NewEmbeddingService(db, "ALL_MINILM_L12_V2")
	if err != nil {
		t.Fatalf("NewEmbeddingService failed: %v", err)
	}
	store := NewMemoryStore(db, "test-agent", emb)

	mock.ExpectQuery("SELECT memory_id, importance FROM PICO_MEMORIES").
		WillReturnError(errors.New("sql: no rows in result set"))
	mock.ExpectQuery("VECTOR_DISTANCE").
		WillReturnError(errors.New("ORA-40284: model does not exist"))
	mock.ExpectExec("INSERT INTO PICO_MEMORIES").
		WillReturnError(errors.New("ORA-40284: model does not exist"))
	mock.ExpectExec("INSERT INTO PICO_MEMORIES").
		WithArgs(sqlmock.AnyArg(), "test-agent", "Remember this", 0.8, "fact").
		WillReturnResult(sqlmock.NewResult(0, 1))

	if _, err := store.Remember("Remember this", 0.8, "fact"); err != nil {
		t.Fatalf("Remember should fall back on ORA-40284, got error: %v", err)
	}
	if err := mock.ExpectationsWereMet(); err != nil {
		t.Errorf("unfulfilled expectations: %v", err)
	}
}

// Unrelated database failures must not be hidden by the ONNX fallback.
func TestMemoryStore_RememberPropagatesUnrelatedError(t *testing.T) {
	db, mock, err := sqlmock.New(sqlmock.QueryMatcherOption(sqlmock.QueryMatcherRegexp))
	if err != nil {
		t.Fatalf("failed to create sqlmock: %v", err)
	}
	emb, err := NewEmbeddingService(db, "ALL_MINILM_L12_V2")
	if err != nil {
		t.Fatalf("NewEmbeddingService failed: %v", err)
	}
	store := NewMemoryStore(db, "test-agent", emb)

	mock.ExpectQuery("SELECT memory_id, importance FROM PICO_MEMORIES").
		WillReturnError(errors.New("sql: no rows in result set"))
	mock.ExpectQuery("VECTOR_DISTANCE").
		WillReturnError(errors.New("sql: no rows in result set"))
	mock.ExpectExec("INSERT INTO PICO_MEMORIES").
		WillReturnError(errors.New("ORA-00001: unique constraint violated"))

	_, err = store.Remember("Remember this", 0.9, "fact")
	if err == nil || !strings.Contains(err.Error(), "ORA-00001") {
		t.Fatalf("Remember should propagate unrelated error, got: %v", err)
	}
	if err := mock.ExpectationsWereMet(); err != nil {
		t.Errorf("unfulfilled expectations: %v", err)
	}
}

// Updating a daily note after a failed vector update must clear any stale
// embedding on the existing row.
func TestMemoryStore_AppendTodayClearsStaleEmbeddingOnFallback(t *testing.T) {
	db, mock, err := sqlmock.New(sqlmock.QueryMatcherOption(sqlmock.QueryMatcherRegexp))
	if err != nil {
		t.Fatalf("failed to create sqlmock: %v", err)
	}
	emb, err := NewEmbeddingService(db, "ALL_MINILM_L12_V2")
	if err != nil {
		t.Fatalf("NewEmbeddingService failed: %v", err)
	}
	store := NewMemoryStore(db, "test-agent", emb)

	existing := sqlmock.NewRows([]string{"content"}).AddRow("existing note")
	mock.ExpectQuery("SELECT content FROM PICO_DAILY_NOTES").
		WithArgs("test-agent").WillReturnRows(existing)
	mock.ExpectExec("SET content = :1, embedding = VECTOR_EMBEDDING").
		WillReturnError(errors.New("ORA-40284: model does not exist"))
	mock.ExpectExec(`SET content = :1, embedding = NULL, updated_at = CURRENT_TIMESTAMP`).
		WithArgs("existing note\nnext", "test-agent").
		WillReturnResult(sqlmock.NewResult(0, 1))

	if err := store.AppendToday("next"); err != nil {
		t.Fatalf("AppendToday should fall back, got error: %v", err)
	}
	if err := mock.ExpectationsWereMet(); err != nil {
		t.Errorf("unfulfilled expectations: %v", err)
	}
}

// When vector recall fails (model missing), Recall degrades to keyword
// recall over the same table instead of erroring.
func TestMemoryStore_RecallFallsBackToKeyword(t *testing.T) {
	db, mock, err := sqlmock.New(sqlmock.QueryMatcherOption(sqlmock.QueryMatcherRegexp))
	if err != nil {
		t.Fatalf("failed to create sqlmock: %v", err)
	}
	emb, err := NewEmbeddingService(db, "ALL_MINILM_L12_V2")
	if err != nil {
		t.Fatalf("NewEmbeddingService failed: %v", err)
	}
	store := NewMemoryStore(db, "test-agent", emb)

	mock.ExpectQuery("VECTOR_DISTANCE").
		WillReturnError(errors.New("ORA-00904: ALL_MINILM_L12_V2 invalid identifier"))
	rows := sqlmock.NewRows([]string{"memory_id", "content", "importance", "category"}).
		AddRow("mem-1", "User prefers Oracle Database for memory", 0.9, "preference")
	mock.ExpectQuery("LOWER\\(content\\) LIKE").WillReturnRows(rows)
	mock.ExpectExec("UPDATE PICO_MEMORIES SET accessed_at").
		WillReturnResult(sqlmock.NewResult(0, 1))

	results, err := store.Recall("oracle database memory", 5)
	if err != nil {
		t.Fatalf("Recall should fall back to keyword, got error: %v", err)
	}
	if len(results) != 1 || results[0].MemoryID != "mem-1" {
		t.Fatalf("unexpected recall results: %+v", results)
	}
	if results[0].Score <= 0 || results[0].Score > 1 {
		t.Errorf("keyword score out of range: %v", results[0].Score)
	}
	if err := mock.ExpectationsWereMet(); err != nil {
		t.Errorf("unfulfilled expectations: %v", err)
	}
}

// Recall must not swallow unrelated query failures.
func TestMemoryStore_RecallPropagatesUnrelatedError(t *testing.T) {
	db, mock, err := sqlmock.New(sqlmock.QueryMatcherOption(sqlmock.QueryMatcherRegexp))
	if err != nil {
		t.Fatalf("failed to create sqlmock: %v", err)
	}
	emb, err := NewEmbeddingService(db, "ALL_MINILM_L12_V2")
	if err != nil {
		t.Fatalf("NewEmbeddingService failed: %v", err)
	}
	store := NewMemoryStore(db, "test-agent", emb)

	mock.ExpectQuery("VECTOR_DISTANCE").
		WillReturnError(errors.New("ORA-03113: end-of-file on communication channel"))

	_, err = store.Recall("oracle database memory", 5)
	if err == nil || !strings.Contains(err.Error(), "ORA-03113") {
		t.Fatalf("Recall should propagate unrelated error, got: %v", err)
	}
	if err := mock.ExpectationsWereMet(); err != nil {
		t.Errorf("unfulfilled expectations: %v", err)
	}
}

func TestKeywordTokens(t *testing.T) {
	got := keywordTokens("What database, database! does the AI use?")
	want := map[string]bool{"what": true, "database": true, "does": true, "the": true, "use": true}
	if len(got) != len(want) {
		t.Fatalf("keywordTokens = %v, want keys of %v", got, want)
	}
	for _, tok := range got {
		if !want[tok] {
			t.Errorf("unexpected token %q", tok)
		}
	}
}
