# SearchPort adapters (InMem and Typesense REST v1) for OKF Knowledge Graph & Text Corpora

.normalize_search_text <- function(text) {
  if (is.null(text) || length(text) == 0) return("")
  val <- tolower(trimws(as.character(text[1])))
  if (val == "") return("")
  folded <- iconv(val, from = "UTF-8", to = "ASCII//TRANSLIT")
  if (is.na(folded)) val else gsub("['`^~\"]", "", folded)
}

.validate_search_doc <- function(doc) {
  if (!is.list(doc) || is.null(doc$id) || trimws(as.character(doc$id)) == "") {
    stop("SearchDocument$id cannot be empty")
  }
  layer <- toupper(trimws(as.character(if (is.null(doc$access_layer)) "L0" else doc$access_layer)))
  if (!(layer %in% c("L0", "L1", "L2", "L3"))) {
    stop(sprintf("Unknown access_layer '%s'", layer))
  }
  if (layer == "L3") {
    stop(sprintf("L3_INDEXING_PROHIBITED: document '%s' declares access_layer=L3", doc$id))
  }
  doc$id <- trimws(as.character(doc$id))
  doc$doc_kind <- tolower(trimws(as.character(if (is.null(doc$doc_kind)) "document" else doc$doc_kind)))
  doc$title <- if (is.null(doc$title)) "" else as.character(doc$title)
  doc$content <- if (is.null(doc$content)) "" else as.character(doc$content)
  doc$domain <- if (is.null(doc$domain)) "" else as.character(doc$domain)
  doc$nature <- if (is.null(doc$nature)) "" else as.character(doc$nature)
  doc$access_layer <- layer
  if (is.null(doc$tags)) doc$tags <- character(0)
  if (is.null(doc$skos_concepts)) doc$skos_concepts <- character(0)
  if (is.null(doc$references)) doc$references <- character(0)
  doc
}

#' Create an In-Memory SearchPort adapter
#' @export
datamesh_search_adapter_inmem <- function() {
  store <- new.env(parent = emptyenv())
  store$docs <- list()

  adapter <- new.env(parent = emptyenv())
  adapter$name <- "inmem"
  adapter$health <- function() TRUE
  adapter$index <- function(docs) {
    validated <- lapply(docs, .validate_search_doc)
    for (d in validated) {
      store$docs[[d$id]] <- d
    }
    length(validated)
  }
  adapter$delete <- function(ids) {
    for (id in ids) {
      store$docs[[as.character(id)]] <- NULL
    }
    invisible(TRUE)
  }
  adapter$search <- function(query_obj) {
    q <- if (is.character(query_obj)) list(query = query_obj) else query_obj
    q_str <- trimws(if (is.null(q$query)) "*" else as.character(q$query))
    match_all <- (q_str == "" || q_str == "*")
    tokens <- if (match_all) character(0) else strsplit(.normalize_search_text(q_str), "\\s+")[[1]]
    allowed_layers <- toupper(if (is.null(q$allowed_layers) || length(q$allowed_layers) == 0) "L0" else as.character(q$allowed_layers))
    allowed_layers <- allowed_layers[allowed_layers != "L3"]
    if (length(allowed_layers) == 0) allowed_layers <- "L0"

    doc_kinds <- if (!is.null(q$doc_kinds)) tolower(as.character(q$doc_kinds)) else character(0)
    domains <- if (!is.null(q$domains)) vapply(as.character(q$domains), .normalize_search_text, character(1)) else character(0)
    limit <- if (is.null(q$limit) || as.integer(q$limit) <= 0L) 20L else min(as.integer(q$limit), 200L)
    facet_by <- if (!is.null(q$facet_by)) tolower(as.character(q$facet_by)) else character(0)

    hits <- list()
    facets <- list()
    for (doc in store$docs) {
      if (!(doc$access_layer %in% allowed_layers)) next
      if (length(doc_kinds) > 0 && !(doc$doc_kind %in% doc_kinds)) next
      if (length(domains) > 0 && !(.normalize_search_text(doc$domain) %in% domains)) next

      score <- 1.0
      if (!match_all) {
        score <- 0.0
        t_norm <- .normalize_search_text(doc$title)
        c_norm <- .normalize_search_text(doc$content)
        tags_norm <- .normalize_search_text(paste(doc$tags, collapse = " "))
        ok <- TRUE
        for (tok in tokens) {
          ts <- 0.0
          if (grepl(tok, t_norm, fixed = TRUE)) ts <- ts + 3.0
          if (grepl(tok, tags_norm, fixed = TRUE)) ts <- ts + 2.0
          if (grepl(tok, c_norm, fixed = TRUE)) ts <- ts + 1.0
          if (ts <= 0.0) {
            ok <- FALSE
            break
          }
          score <- score + ts
        }
        if (!ok) next
      }

      for (fb in facet_by) {
        if (is.null(facets[[fb]])) facets[[fb]] <- list()
        val <- as.character(doc[[fb]])
        if (length(val) == 1L && val != "") {
          cur <- facets[[fb]][[val]]
          facets[[fb]][[val]] <- if (is.null(cur)) 1L else cur + 1L
        }
      }
      hits[[length(hits) + 1L]] <- list(document = doc, score = score)
    }

    if (length(hits) > 1L) {
      ord <- order(-vapply(hits, function(h) h$score, numeric(1)))
      hits <- hits[ord]
    }
    total <- length(hits)
    if (total > limit) hits <- hits[seq_len(limit)]

    list(query = q_str, engine = "inmem", total = total, hits = hits, facets = facets)
  }
  adapter
}

#' Create a Typesense REST v1 SearchPort adapter
#' @export
datamesh_search_adapter_typesense <- function(base_url, api_key, collection = "okf_knowledge", http_fn = NULL) {
  clean_url <- sub("/+$", "", trimws(as.character(base_url)))
  if (!grepl("^https?://[^/]+", clean_url, ignore.case = TRUE)) {
    stop(sprintf("OE6-INVALID-SCHEME: Typesense base_url must use http:// or https://, got '%s'", base_url))
  }
  col_enc <- utils::URLencode(as.character(collection), reserved = TRUE)
  key_str <- trimws(as.character(api_key))

  do_http <- if (!is.null(http_fn)) {
    http_fn
  } else {
    function(method, url, body = NULL, content_type = NULL) {
      if (!requireNamespace("curl", quietly = TRUE)) {
        stop("curl package is required for HTTP calls to Typesense")
      }
      h <- curl::new_handle()
      hdrs <- c(`X-TYPESENSE-API-KEY` = key_str)
      if (!is.null(content_type)) hdrs[["Content-Type"]] <- content_type
      curl::handle_setheaders(h, .list = hdrs)
      curl::handle_setopt(h, customrequest = method)
      if (!is.null(body)) {
        curl::handle_setopt(h, postfields = body)
      }
      resp <- curl::curl_fetch_memory(url, handle = h)
      list(status = as.integer(resp$status_code), body = rawToChar(resp$content))
    }
  }

  adapter <- new.env(parent = emptyenv())
  adapter$name <- "typesense"
  adapter$health <- function() {
    resp <- do_http("GET", paste0(clean_url, "/health"), NULL, NULL)
    resp$status == 200L
  }
  adapter$index <- function(docs) {
    validated <- lapply(docs, .validate_search_doc)
    if (length(validated) == 0L) return(0L)
    lines <- vapply(validated, function(d) as.character(jsonlite::toJSON(d, auto_unbox = TRUE)), character(1))
    ndjson <- paste(lines, collapse = "\n")
    url <- sprintf("%s/collections/%s/documents/import?action=upsert", clean_url, col_enc)
    resp <- do_http("POST", url, ndjson, "text/plain")
    if (resp$status < 200L || resp$status >= 300L) {
      stop(sprintf("Typesense import failed (HTTP %d): %s", resp$status, resp$body))
    }
    length(validated)
  }
  adapter$search <- function(query_obj) {
    q <- if (is.character(query_obj)) list(query = query_obj) else query_obj
    q_str <- trimws(if (is.null(q$query)) "*" else as.character(q$query))
    if (q_str == "") q_str <- "*"
    allowed <- toupper(if (is.null(q$allowed_layers) || length(q$allowed_layers) == 0L) "L0" else as.character(q$allowed_layers))
    allowed <- allowed[allowed != "L3"]
    if (length(allowed) == 0L) allowed <- "L0"

    filters <- c(sprintf("access_layer:=[%s]", paste(allowed, collapse = ",")))
    if (!is.null(q$doc_kinds) && length(q$doc_kinds) > 0L) {
      filters <- c(filters, sprintf("doc_kind:=[%s]", paste(q$doc_kinds, collapse = ",")))
    }
    if (!is.null(q$domains) && length(q$domains) > 0L) {
      filters <- c(filters, sprintf("domain:=[%s]", paste(q$domains, collapse = ",")))
    }
    limit <- if (is.null(q$limit) || as.integer(q$limit) <= 0L) 20L else min(as.integer(q$limit), 200L)

    params <- c(
      sprintf("q=%s", utils::URLencode(q_str, reserved = TRUE)),
      sprintf("query_by=%s", utils::URLencode("title,content,tags,skos_concepts,domain", reserved = TRUE)),
      sprintf("filter_by=%s", utils::URLencode(paste(filters, collapse = " && "), reserved = TRUE)),
      sprintf("per_page=%d", limit)
    )
    if (!is.null(q$facet_by) && length(q$facet_by) > 0L) {
      params <- c(params, sprintf("facet_by=%s", utils::URLencode(paste(q$facet_by, collapse = ","), reserved = TRUE)))
    }
    url <- sprintf("%s/collections/%s/documents/search?%s", clean_url, col_enc, paste(params, collapse = "&"))
    resp <- do_http("GET", url, NULL, NULL)
    if (resp$status < 200L || resp$status >= 300L) {
      stop(sprintf("Typesense search failed (HTTP %d): %s", resp$status, resp$body))
    }
    parsed <- jsonlite::fromJSON(resp$body, simplifyVector = FALSE)
    list(
      query = q_str,
      engine = "typesense",
      total = if (is.null(parsed$found)) length(parsed$hits) else as.integer(parsed$found),
      hits = parsed$hits,
      facets = parsed$facet_counts
    )
  }
  adapter$delete <- function(ids) {
    for (id in ids) {
      id_enc <- utils::URLencode(as.character(id), reserved = TRUE)
      url <- sprintf("%s/collections/%s/documents/%s", clean_url, col_enc, id_enc)
      do_http("DELETE", url, NULL, NULL)
    }
    invisible(TRUE)
  }
  adapter
}

#' Index OKF SearchDocuments via any SearchPort adapter
#' @export
datamesh_index <- function(docs, adapter) {
  adapter$index(docs)
}

#' Search OKF Knowledge Graph & Text Corpora via any SearchPort adapter
#' @export
datamesh_search_docs <- function(
  query,
  adapter,
  doc_kinds = NULL,
  domains = NULL,
  allowed_layers = c("L0"),
  facet_by = NULL,
  limit = 20L
) {
  adapter$search(list(
    query = query,
    doc_kinds = doc_kinds,
    domains = domains,
    allowed_layers = allowed_layers,
    facet_by = facet_by,
    limit = limit
  ))
}

dm_search_adapter_inmem <- datamesh_search_adapter_inmem
dm_search_adapter_typesense <- datamesh_search_adapter_typesense
dm_index <- datamesh_index
dm_search_docs <- datamesh_search_docs
