test_that("SearchPort InMem and Typesense adapters enforce L3 block and L0 isolation", {
  inmem <- datamesh_search_adapter_inmem()
  expect_true(inmem$health())

  expect_error(
    datamesh_index(list(list(id = "l3", title = "Secret", access_layer = "L3")), inmem),
    "L3_INDEXING_PROHIBITED"
  )

  n <- datamesh_index(list(
    list(id = "ley-164", doc_kind = "law", title = "Ley N 164 Constitución", content = "Firma digital", domain = "Legal", access_layer = "L0"),
    list(id = "inf-l2", doc_kind = "document", title = "Auditoría Constitución", content = "Privado", domain = "Legal", access_layer = "L2")
  ), inmem)
  expect_equal(n, 2L)

  res <- datamesh_search_docs("constitucion", inmem, facet_by = c("doc_kind"))
  expect_equal(res$total, 1L)
  expect_equal(res$hits[[1]]$document$id, "ley-164")
  expect_equal(res$facets$doc_kind$law, 1L)

  seen <- new.env(parent = emptyenv())
  seen$calls <- list()
  mock_http <- function(method, url, body = NULL, content_type = NULL) {
    seen$calls[[length(seen$calls) + 1L]] <- list(method = method, url = url, body = body)
    if (grepl("/health$", url)) {
      return(list(status = 200L, body = '{"ok":true}'))
    }
    if (grepl("/documents/search", url)) {
      return(list(
        status = 200L,
        body = '{"found":1,"hits":[{"document":{"id":"ley-164","doc_kind":"law","title":"Ley 164","access_layer":"L0"}}],"facet_counts":[]}'
      ))
    }
    list(status = 200L, body = '{"success":true}')
  }

  ts <- datamesh_search_adapter_typesense("http://localhost:8108", "ts-key", http_fn = mock_http)
  expect_true(ts$health())
  expect_error(
    datamesh_index(list(list(id = "l3", title = "Secret", access_layer = "L3")), ts),
    "L3_INDEXING_PROHIBITED"
  )
  datamesh_index(list(list(id = "ley-164", doc_kind = "law", title = "Ley 164")), ts)
  ts_res <- datamesh_search_docs("ley", ts, doc_kinds = c("law"))
  expect_equal(ts_res$engine, "typesense")
  expect_equal(ts_res$total, 1L)
})
