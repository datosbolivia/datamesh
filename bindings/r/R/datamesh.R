# Package-level environment holding C-ABI library reference and cache
.datamesh_env <- new.env(parent = emptyenv())
.datamesh_env$lib <- NULL
.datamesh_env$default_catalog_url <- "https://datosbolivia.github.io/llms.txt"
.datamesh_env$okf_implicit_context <- "urn:okf:ns:v0.3"

.onLoad <- function(libname, pkgname) {
  # Look for compiled Go core shared library libdatamesh.so / libdatamesh.dylib / datamesh.dll
  lib_path <- Sys.getenv("DATAMESH_LIB_PATH", "")
  if (lib_path == "" || !file.exists(lib_path)) {
    candidates <- c(
      "libdatamesh.so",
      "libdatamesh.dylib",
      "datamesh.dll",
      file.path(system.file(package = "datamesh"), "libs", "libdatamesh.so"),
      file.path(getwd(), "libdatamesh.so"),
      file.path(getwd(), "core-go", "libdatamesh.so"),
      file.path(getwd(), "..", "open-knowledge-format", "bin", "libdatamesh.so"),
      file.path(getwd(), "..", "..", "..", "open-knowledge-format", "bin", "libdatamesh.so")
    )
    for (cand in candidates) {
      if (file.exists(cand)) {
        lib_path <- cand
        break
      }
    }
  }

  if (lib_path != "" && file.exists(lib_path)) {
    tryCatch({
      dyn.load(lib_path)
      .datamesh_env$lib <- lib_path
      # Initialize runtime via C-ABI
      .C("DataMeshInit", as.character(""), res = character(1))
    }, error = function(e) {
      .datamesh_env$lib <- NULL
    })
  }
}

#' Call Go Core C-ABI function returning parsed JSON response
#' @keywords internal
.call_c_abi <- function(func_name, ...) {
  if (is.null(.datamesh_env$lib)) return(NULL)
  tryCatch({
    args <- list(...)
    c_args <- lapply(args, function(x) {
      if (is.null(x)) "" else as.character(x)
    })
    res_raw <- do.call(.Call, c(list(func_name), c_args))
    if (!is.null(res_raw)) {
      parsed <- jsonlite::fromJSON(res_raw, simplifyVector = FALSE)
      if (isTRUE(parsed$success)) return(parsed$data)
    }
    NULL
  }, error = function(e) {
    NULL
  })
}

.slugify <- function(text) {
  clean <- tolower(gsub("[^a-zA-Z0-9]+", "_", as.character(text), perl = TRUE))
  gsub("^_+|_+$", "", clean, perl = TRUE)
}

#' Enforce OE6 URL scheme guard (http:// and https:// only on remote URLs)
#' @keywords internal
.validate_remote_url_scheme <- function(raw_ref, allow_sovereign_triad = FALSE) {
  if (is.null(raw_ref) || !is.character(raw_ref)) return(invisible(FALSE))
  trimmed <- trimws(raw_ref[1])
  if (trimmed == "") return(invisible(FALSE))

  m <- regexec("^([a-zA-Z][a-zA-Z0-9+.\\-]*):", trimmed, perl = TRUE)
  matches <- regmatches(trimmed, m)[[1]]
  if (length(matches) < 2) return(invisible(FALSE))

  scheme <- tolower(matches[2])
  has_authority <- grepl("://", trimmed, fixed = TRUE)
  always_explicit <- c("javascript", "data", "mailto", "file", "gopher", "ftp")
  if (!has_authority && !(scheme %in% always_explicit)) {
    # Bare colon triad (e.g. bolivia:censo:votos) or Windows path
    return(invisible(FALSE))
  }
  if (scheme %in% c("http", "https")) {
    return(invisible(TRUE))
  }
  if (isTRUE(allow_sovereign_triad) && (scheme %in% c("okf", "odkf", "datamesh"))) {
    return(invisible(TRUE))
  }
  stop(sprintf(
    "OE6-INVALID-SCHEME: disallowed URI scheme '%s:' in '%s' (only http:// and https:// are permitted)",
    scheme, trimmed
  ))
}

#' Default HTTP GET returning list(status = int, body = character)
#' @keywords internal
.http_get_raw <- function(target_url) {
  .validate_remote_url_scheme(target_url)
  if (requireNamespace("curl", quietly = TRUE)) {
    resp <- curl::curl_fetch_memory(target_url)
    return(list(status = as.integer(resp$status_code), body = rawToChar(resp$content)))
  }
  lines <- readLines(target_url, warn = FALSE, encoding = "UTF-8")
  list(status = 200L, body = paste(lines, collapse = "\n"))
}

#' Probe /.well-known/okf.json first with fallback to /.well-known/datamesh.json
#' @keywords internal
.probe_well_known <- function(target_url, fetch_fn = NULL) {
  .validate_remote_url_scheme(target_url)
  trimmed <- trimws(target_url)
  if (!grepl("^https?://", trimmed, ignore.case = TRUE, perl = TRUE)) {
    return(NULL)
  }

  m <- regexec("^(https?://[^/?#]+)(/[^?#]*)?", trimmed, ignore.case = TRUE, perl = TRUE)
  parts <- regmatches(trimmed, m)[[1]]
  if (length(parts) < 2) return(NULL)
  origin <- parts[2]
  raw_path <- if (length(parts) >= 3) parts[3] else ""
  base_path <- sub("/+$", "", raw_path, perl = TRUE)
  if (grepl("\\.(txt|md|yaml|yml|json)$", base_path, ignore.case = TRUE, perl = TRUE)) {
    slash_idx <- regexpr("/[^/]*$", base_path, perl = TRUE)
    base_path <- if (slash_idx > 1) substr(base_path, 1, slash_idx - 1) else ""
  }

  candidates <- character(0)
  if (base_path != "" && base_path != "/") {
    candidates <- c(
      candidates,
      paste0(origin, base_path, "/.well-known/okf.json"),
      paste0(origin, base_path, "/.well-known/datamesh.json")
    )
  }
  candidates <- c(
    candidates,
    paste0(origin, "/.well-known/okf.json"),
    paste0(origin, "/.well-known/datamesh.json")
  )
  candidates <- unique(candidates)

  getter <- if (is.null(fetch_fn)) .http_get_raw else fetch_fn
  for (cand in candidates) {
    res <- tryCatch(getter(cand), error = function(e) NULL)
    if (!is.null(res) && is.numeric(res$status) && res$status >= 200L && res$status < 300L && is.character(res$body)) {
      parsed <- tryCatch(jsonlite::fromJSON(res$body, simplifyVector = FALSE), error = function(e) NULL)
      if (is.list(parsed) && (!is.null(parsed$catalog) || !is.null(parsed$schema_version) || !is.null(parsed$capabilities))) {
        return(parsed)
      }
    }
  }
  NULL
}

#' Split UTF-8 OKF Markdown into YAML frontmatter and body
#' @keywords internal
.split_concept_document <- function(raw_text) {
  if (is.null(raw_text) || !is.character(raw_text) || raw_text == "") {
    return(list(frontmatter = "", body = "", has_frontmatter = FALSE))
  }
  norm <- gsub("\r\n", "\n", raw_text, fixed = TRUE)
  norm <- gsub("\r", "\n", norm, fixed = TRUE)
  lines <- strsplit(norm, "\n", fixed = TRUE)[[1]]
  if (length(lines) < 2 || trimws(lines[1], which = "right") != "---") {
    return(list(frontmatter = "", body = raw_text, has_frontmatter = FALSE))
  }
  for (i in 2:length(lines)) {
    if (trimws(lines[i], which = "right") == "---") {
      fm <- if (i > 2) paste(lines[2:(i - 1)], collapse = "\n") else ""
      body <- if (i < length(lines)) paste(lines[(i + 1):length(lines)], collapse = "\n") else ""
      return(list(frontmatter = fm, body = body, has_frontmatter = TRUE))
    }
  }
  list(frontmatter = "", body = raw_text, has_frontmatter = FALSE)
}

.unquote_yaml_str <- function(s) {
  s <- trimws(s)
  if (nchar(s) >= 2 && startsWith(s, "\"") && endsWith(s, "\"")) {
    inner <- substr(s, 2, nchar(s) - 1)
    inner <- gsub("\\\"", "\"", inner, fixed = TRUE)
    inner <- gsub("\\\\", "\\", inner, fixed = TRUE)
    return(inner)
  }
  if (nchar(s) >= 2 && startsWith(s, "'") && endsWith(s, "'")) {
    inner <- substr(s, 2, nchar(s) - 1)
    return(gsub("''", "'", inner, fixed = TRUE))
  }
  s
}

.split_top_level_commas <- function(inner) {
  parts <- character(0)
  curr <- ""
  quote <- NULL
  depth <- 0L
  chars <- strsplit(inner, "", fixed = TRUE)[[1]]
  i <- 1L
  n <- length(chars)
  while (i <= n) {
    ch <- chars[i]
    if (!is.null(quote)) {
      curr <- paste0(curr, ch)
      if (ch == "\\" && quote == "\"" && i < n) {
        i <- i + 1L
        curr <- paste0(curr, chars[i])
      } else if (ch == quote) {
        quote <- NULL
      }
    } else {
      if (ch == "\"" || ch == "'") {
        quote <- ch
        curr <- paste0(curr, ch)
      } else if (ch == "[" || ch == "{") {
        depth <- depth + 1L
        curr <- paste0(curr, ch)
      } else if (ch == "]" || ch == "}") {
        depth <- max(0L, depth - 1L)
        curr <- paste0(curr, ch)
      } else if (ch == "," && depth == 0L) {
        if (trimws(curr) != "") parts <- c(parts, trimws(curr))
        curr <- ""
      } else {
        curr <- paste0(curr, ch)
      }
    }
    i <- i + 1L
  }
  if (trimws(curr) != "") parts <- c(parts, trimws(curr))
  parts
}

.split_yaml_kv <- function(text) {
  chars <- strsplit(text, "", fixed = TRUE)[[1]]
  quote <- NULL
  depth <- 0L
  i <- 1L
  n <- length(chars)
  while (i <= n) {
    ch <- chars[i]
    if (!is.null(quote)) {
      if (ch == "\\" && quote == "\"") {
        i <- i + 1L
      } else if (ch == quote) {
        quote <- NULL
      }
    } else {
      if (ch == "\"" || ch == "'") {
        quote <- ch
      } else if (ch == "[" || ch == "{") {
        depth <- depth + 1L
      } else if (ch == "]" || ch == "}") {
        depth <- max(0L, depth - 1L)
      } else if (ch == ":" && depth == 0L) {
        next_ch <- if (i < n) chars[i + 1L] else ""
        if (next_ch == "" || next_ch == " " || next_ch == "\t") {
          raw_key <- trimws(substr(text, 1L, i - 1L))
          val_str <- if (i < n) trimws(substr(text, i + 1L, n)) else ""
          return(list(key = .unquote_yaml_str(raw_key), value = val_str))
        }
      }
    }
    i <- i + 1L
  }
  NULL
}

.parse_yaml_scalar_or_flow <- function(raw) {
  s <- trimws(raw)
  if (s == "" || s == "null" || s == "~") return(NULL)
  if (s == "true") return(TRUE)
  if (s == "false") return(FALSE)
  if ((startsWith(s, "\"") && endsWith(s, "\"")) || (startsWith(s, "'") && endsWith(s, "'"))) {
    return(.unquote_yaml_str(s))
  }
  if (startsWith(s, "[") && endsWith(s, "]")) {
    inner <- trimws(substr(s, 2L, nchar(s) - 1L))
    if (inner == "") return(list())
    items <- .split_top_level_commas(inner)
    return(lapply(items, .parse_yaml_scalar_or_flow))
  }
  if (startsWith(s, "{") && endsWith(s, "}")) {
    inner <- trimws(substr(s, 2L, nchar(s) - 1L))
    if (inner == "") return(list())
    out <- list()
    for (part in .split_top_level_commas(inner)) {
      kv <- .split_yaml_kv(part)
      if (!is.null(kv)) {
        out[[kv$key]] <- if (kv$value == "") NULL else .parse_yaml_scalar_or_flow(kv$value)
      }
    }
    return(out)
  }
  if (grepl("^-?\\d+$", s, perl = TRUE)) return(as.integer(s))
  if (grepl("^-?\\d+\\.\\d+$", s, perl = TRUE)) return(as.numeric(s))
  s
}

.strip_yaml_comment <- function(line) {
  chars <- strsplit(line, "", fixed = TRUE)[[1]]
  quote <- NULL
  i <- 1L
  n <- length(chars)
  while (i <= n) {
    ch <- chars[i]
    if (!is.null(quote)) {
      if (ch == "\\" && quote == "\"") {
        i <- i + 1L
      } else if (ch == quote) {
        quote <- NULL
      }
    } else {
      if (ch == "\"" || ch == "'") {
        quote <- ch
      } else if (ch == "#" && (i == 1L || grepl("\\s", chars[i - 1L], perl = TRUE))) {
        return(trimws(substr(line, 1L, i - 1L), which = "right"))
      }
    }
    i <- i + 1L
  }
  line
}

#' Pure-R indent-aware YAML frontmatter parser
#' @keywords internal
.parse_yaml_document <- function(yaml_text) {
  raw_lines <- strsplit(gsub("\r\n", "\n", yaml_text, fixed = TRUE), "\n", fixed = TRUE)[[1]]
  lines <- list()
  for (rl in raw_lines) {
    clean <- trimws(.strip_yaml_comment(rl), which = "right")
    if (trimws(clean) == "" || startsWith(trimws(clean), "#")) next
    m <- regexpr("\\S", clean, perl = TRUE)
    indent <- as.integer(m[1]) - 1L
    lines[[length(lines) + 1L]] <- list(indent = indent, text = trimws(clean))
  }
  n_lines <- length(lines)
  if (n_lines == 0L) return(list())

  parse_block <- function(idx, min_indent) {
    if (idx > n_lines) return(list(value = list(), next_idx = idx))
    first <- lines[[idx]]
    if (first$text == "-" || startsWith(first$text, "- ")) {
      return(parse_seq(idx, first$indent))
    }
    parse_map(idx, min_indent)
  }

  parse_seq <- function(start_idx, seq_indent) {
    arr <- list()
    i <- start_idx
    while (i <= n_lines) {
      ln <- lines[[i]]
      if (ln$indent != seq_indent) break
      if (!(ln$text == "-" || startsWith(ln$text, "- "))) break
      after_dash <- if (ln$text == "-") "" else trimws(substr(ln$text, 3L, nchar(ln$text)))
      i <- i + 1L
      if (after_dash == "") {
        if (i <= n_lines && lines[[i]]$indent > seq_indent) {
          child <- parse_block(i, lines[[i]]$indent)
          arr[[length(arr) + 1L]] <- child$value
          i <- child$next_idx
        } else {
          arr[[length(arr) + 1L]] <- NULL
        }
        next
      }
      kv <- if (!startsWith(after_dash, "{") && !startsWith(after_dash, "[")) .split_yaml_kv(after_dash) else NULL
      if (!is.null(kv)) {
        item_obj <- list()
        if (kv$value == "") {
          if (i <= n_lines && (lines[[i]]$indent > seq_indent + 2L ||
            (lines[[i]]$indent > seq_indent && (lines[[i]]$text == "-" || startsWith(lines[[i]]$text, "- "))))) {
            child <- parse_block(i, lines[[i]]$indent)
            item_obj[[kv$key]] <- child$value
            i <- child$next_idx
          } else {
            item_obj[[kv$key]] <- NULL
          }
        } else {
          item_obj[[kv$key]] <- .parse_yaml_scalar_or_flow(kv$value)
        }
        if (i <= n_lines && lines[[i]]$indent > seq_indent) {
          rest <- parse_map(i, lines[[i]]$indent)
          for (rk in names(rest$value)) item_obj[[rk]] <- rest$value[[rk]]
          i <- rest$next_idx
        }
        arr[[length(arr) + 1L]] <- item_obj
      } else {
        arr[[length(arr) + 1L]] <- .parse_yaml_scalar_or_flow(after_dash)
      }
    }
    list(value = arr, next_idx = i)
  }

  parse_map <- function(start_idx, map_indent) {
    obj <- list()
    i <- start_idx
    while (i <= n_lines) {
      ln <- lines[[i]]
      if (ln$indent < map_indent) break
      if (ln$indent > map_indent) {
        i <- i + 1L
        next
      }
      if (ln$text == "-" || startsWith(ln$text, "- ")) break
      kv <- .split_yaml_kv(ln$text)
      if (is.null(kv)) {
        i <- i + 1L
        next
      }
      i <- i + 1L
      if (kv$value == "") {
        if (i <= n_lines && (lines[[i]]$indent > map_indent ||
          (lines[[i]]$indent == map_indent && (lines[[i]]$text == "-" || startsWith(lines[[i]]$text, "- "))))) {
          child <- parse_block(i, lines[[i]]$indent)
          obj[[kv$key]] <- child$value
          i <- child$next_idx
        } else {
          obj[[kv$key]] <- NULL
        }
      } else {
        obj[[kv$key]] <- .parse_yaml_scalar_or_flow(kv$value)
      }
    }
    list(value = obj, next_idx = i)
  }

  parse_block(1L, lines[[1]]$indent)$value
}

.format_yaml_scalar <- function(val) {
  if (is.null(val)) return("null")
  if (is.logical(val)) return(if (isTRUE(val)) "true" else "false")
  if (is.numeric(val)) return(as.character(val))
  s <- as.character(val)
  needs_quote <- s == "" || s %in% c("true", "false", "null", "~") ||
    grepl("^-?\\d+(?:\\.\\d+)?$", s, perl = TRUE) ||
    grepl("[:#\n\r\"']", s, perl = TRUE) ||
    grepl("^[-?\\[\\]{}&*!|>%@`]", s, perl = TRUE) ||
    trimws(s) != s
  if (needs_quote) {
    escaped <- gsub("\\", "\\\\", s, fixed = TRUE)
    escaped <- gsub("\"", "\\\"", escaped, fixed = TRUE)
    return(paste0("\"", escaped, "\""))
  }
  s
}

.format_yaml_key <- function(k) {
  if (grepl("^[@*\\-&!|>%]", k, perl = TRUE) || grepl("[\\s#\"'{}[\\]]", k, perl = TRUE)) {
    return(paste0("\"", k, "\""))
  }
  k
}

.serialize_yaml_document <- function(obj, indent_level = 0L) {
  pad <- paste(rep("  ", indent_level), collapse = "")
  out <- character(0)
  for (k in names(obj)) {
    v <- obj[[k]]
    if (is.null(v)) next
    key_str <- .format_yaml_key(k)
    if (is.list(v) && is.null(names(v))) {
      if (length(v) == 0L) {
        out <- c(out, paste0(pad, key_str, ": []"))
      } else {
        out <- c(out, paste0(pad, key_str, ":"))
        for (item in v) {
          if (is.list(item) && !is.null(names(item))) {
            item_keys <- names(item)
            item_keys <- item_keys[!vapply(item, is.null, logical(1))]
            if (length(item_keys) == 0L) {
              out <- c(out, paste0(pad, "  - {}"))
            } else {
              fk <- item_keys[1]
              fv <- item[[fk]]
              if (is.list(fv)) {
                out <- c(out, paste0(pad, "  - ", .format_yaml_key(fk), ":"))
                out <- c(out, .serialize_yaml_value(fv, indent_level + 3L))
              } else {
                out <- c(out, paste0(pad, "  - ", .format_yaml_key(fk), ": ", .format_yaml_scalar(fv)))
              }
              if (length(item_keys) > 1L) {
                for (rk in item_keys[-1]) {
                  rv <- item[[rk]]
                  if (is.list(rv)) {
                    out <- c(out, paste0(pad, "    ", .format_yaml_key(rk), ":"))
                    out <- c(out, .serialize_yaml_value(rv, indent_level + 3L))
                  } else {
                    out <- c(out, paste0(pad, "    ", .format_yaml_key(rk), ": ", .format_yaml_scalar(rv)))
                  }
                }
              }
            }
          } else {
            out <- c(out, paste0(pad, "  - ", .format_yaml_scalar(item)))
          }
        }
      }
    } else if (is.list(v) && !is.null(names(v))) {
      non_null <- names(v)[!vapply(v, is.null, logical(1))]
      if (length(non_null) == 0L) {
        out <- c(out, paste0(pad, key_str, ": {}"))
      } else {
        out <- c(out, paste0(pad, key_str, ":"))
        out <- c(out, .serialize_yaml_document(v, indent_level + 1L))
      }
    } else {
      out <- c(out, paste0(pad, key_str, ": ", .format_yaml_scalar(v)))
    }
  }
  paste(out, collapse = "\n")
}

.serialize_yaml_value <- function(val, indent_level) {
  pad <- paste(rep("  ", indent_level), collapse = "")
  if (is.list(val) && !is.null(names(val))) {
    return(.serialize_yaml_document(val, indent_level))
  }
  if (is.list(val)) {
    if (length(val) == 0L) return(paste0(pad, "[]"))
    lines <- character(0)
    for (item in val) {
      if (is.list(item) && !is.null(names(item))) {
        ks <- names(item)[!vapply(item, is.null, logical(1))]
        if (length(ks) == 0L) {
          lines <- c(lines, paste0(pad, "- {}"))
        } else {
          fk <- ks[1]
          lines <- c(lines, paste0(pad, "- ", .format_yaml_key(fk), ": ", .format_yaml_scalar(item[[fk]])))
          if (length(ks) > 1L) {
            for (rk in ks[-1]) {
              lines <- c(lines, paste0(pad, "  ", .format_yaml_key(rk), ": ", .format_yaml_scalar(item[[rk]])))
            }
          }
        }
      } else {
        lines <- c(lines, paste0(pad, "- ", .format_yaml_scalar(item)))
      }
    }
    return(paste(lines, collapse = "\n"))
  }
  paste0(pad, .format_yaml_scalar(val))
}

#' Normalize W3C YAML-LD CURIE keys and deprecated v0.2 aliases
#' @keywords internal
.normalize_w3c_frontmatter <- function(raw_map) {
  if (!is.list(raw_map)) return(list())
  key_map <- list(
    "@type" = "type",
    "@id" = "resource",
    "dcterms:title" = "title",
    "dct:title" = "title",
    "http://purl.org/dc/terms/title" = "title",
    "schema:name" = "title",
    "dcterms:description" = "description",
    "dct:description" = "description",
    "http://purl.org/dc/terms/description" = "description",
    "schema:description" = "description",
    "dcterms:license" = "license",
    "dct:license" = "license",
    "http://purl.org/dc/terms/license" = "license",
    "schema:license" = "license",
    "dcat:keyword" = "tags",
    "schema:keywords" = "tags",
    "dcat:theme" = "skos",
    "dcat:conformsTo" = "contracts",
    "dcterms:conformsTo" = "contracts",
    "dct:conformsTo" = "contracts",
    "dcat:distribution" = "resources",
    "prov:wasDerivedFrom" = "sources",
    "http://www.w3.org/ns/prov#wasDerivedFrom" = "sources",
    "prov:qualifiedGeneration" = "generated",
    "prov:wasGeneratedBy" = "generated",
    "prov:wasAttributedTo" = "verified",
    "odrl:hasPolicy" = "policy",
    "http://www.w3.org/ns/odrl/2/hasPolicy" = "policy",
    "dqv:hasQualityMeasurement" = "quality",
    "okf:staleAfter" = "stale_after",
    "okf:nature" = "nature",
    "okf:status" = "status",
    "okf:dimensions" = "dimensions",
    "okf:policies" = "policies",
    "okf:semanticFields" = "semantic_fields",
    "okf:signatures" = "signatures",
    "skos:exactMatch" = "exact_match",
    "skos:closeMatch" = "close_match",
    "skos:broader" = "broader",
    "dcterms:spatial" = "spatial",
    "dct:spatial" = "spatial",
    "dcterms:temporal" = "temporal",
    "dct:temporal" = "temporal"
  )

  out <- list()
  for (k in names(raw_map)) {
    if (k == "@context") next
    mapped <- key_map[[trimws(k)]]
    if (!is.null(mapped) && !(mapped %in% names(raw_map))) {
      out[[mapped]] <- raw_map[[k]]
    } else {
      out[[k]] <- raw_map[[k]]
    }
  }

  if (is.character(out$type)) {
    uri_map <- list(
      "http://www.w3.org/ns/dcat#Dataset" = "dcat:Dataset",
      "http://www.w3.org/ns/dcat#DataService" = "dcat:DataService",
      "http://www.w3.org/ns/dcat#Catalog" = "dcat:Catalog",
      "http://www.w3.org/2004/02/skos/core#Concept" = "skos:Concept"
    )
    if (!is.null(uri_map[[trimws(out$type)]])) {
      out$type <- uri_map[[trimws(out$type)]]
    }
  }

  if (is.null(out$stale_after) && is.list(out$freshness) && !is.null(out$freshness$expires)) {
    out$stale_after <- out$freshness$expires
  }
  if (is.null(out$sources) && is.list(out$lineage)) {
    if (!is.null(out$lineage$sources)) out$sources <- out$lineage$sources
    else if (!is.null(out$lineage$source)) out$sources <- out$lineage$source
  }
  if (is.list(out$semantic_fields)) {
    out$semantic_fields <- lapply(out$semantic_fields, function(sf) {
      if (is.list(sf) && is.null(sf$concept_id) && !is.null(sf$concept_ref)) {
        sf$concept_id <- sf$concept_ref
      }
      sf
    })
  }
  out
}

#' Strip SQL comments and string literals before OE3 policy evaluation
#' @keywords internal
.strip_sql_comments_and_literals <- function(sql_text) {
  chars <- strsplit(as.character(sql_text), "", fixed = TRUE)[[1]]
  n <- length(chars)
  out <- character(0)
  i <- 1L
  while (i <= n) {
    if (i < n && chars[i] == "-" && chars[i + 1L] == "-") {
      i <- i + 2L
      while (i <= n && chars[i] != "\n") i <- i + 1L
      out <- c(out, " ")
    } else if (i < n && chars[i] == "/" && chars[i + 1L] == "*") {
      i <- i + 2L
      while (i < n && !(chars[i] == "*" && chars[i + 1L] == "/")) i <- i + 1L
      i <- if (i < n) i + 2L else n + 1L
      out <- c(out, " ")
    } else if (chars[i] == "'") {
      out <- c(out, "''")
      i <- i + 1L
      while (i <= n) {
        if (chars[i] == "'") {
          if (i < n && chars[i + 1L] == "'") {
            i <- i + 2L
            next
          }
          i <- i + 1L
          break
        }
        i <- i + 1L
      }
    } else {
      out <- c(out, chars[i])
      i <- i + 1L
    }
  }
  paste(out, collapse = "")
}

#' Enforce OE3 W3C ODRL/DPV zero_microdata (min_group_size >= 5)
#' @keywords internal
.evaluate_policy_access <- function(policy, sql_query = NULL, action = "odrl:read") {
  if (is.null(policy) || (is.character(policy) && trimws(policy) %in% c("", "allow_all"))) {
    return(list(allowed = TRUE, policy = "allow_all", min_group_size = 0L))
  }

  deny <- FALSE
  agg_only <- FALSE
  min_group <- 0L
  restricted_cols <- character(0)

  inspect_policy <- function(p) {
    if (is.null(p)) return()
    if (is.character(p)) {
      norm <- tolower(trimws(p[1]))
      if (norm == "deny") {
        deny <<- TRUE
      } else if (norm == "zero_microdata") {
        agg_only <<- TRUE
        min_group <<- max(min_group, 5L)
      } else if (startsWith(norm, "{")) {
        parsed <- tryCatch(jsonlite::fromJSON(p, simplifyVector = FALSE), error = function(e) NULL)
        if (is.null(parsed)) deny <<- TRUE else inspect_policy(parsed)
      }
      return()
    }
    if (is.list(p)) {
      if (!is.null(p$type) && tolower(as.character(p$type)) %in% c("opa", "rego", "xacml")) {
        deny <<- TRUE
      }
      if (!is.null(p$profile)) inspect_policy(p$profile)
      if (!is.null(p$min_group_size) && is.numeric(p$min_group_size)) {
        min_group <<- max(min_group, as.integer(p$min_group_size))
      }
      if (is.list(p$rules)) {
        for (r in p$rules) {
          if (isTRUE(r$deny_access)) deny <<- TRUE
          if (isTRUE(r$aggregate_only)) {
            agg_only <<- TRUE
            mg <- if (!is.null(r$min_group_size)) as.integer(r$min_group_size) else 5L
            min_group <<- max(min_group, mg)
          }
          if (!is.null(r$pii_columns)) restricted_cols <<- c(restricted_cols, unlist(r$pii_columns))
          if (!is.null(r$hidden_columns)) restricted_cols <<- c(restricted_cols, unlist(r$hidden_columns))
        }
      }
      if (!is.null(p$prohibition) || !is.null(p$`odrl:prohibition`)) {
        prohibs <- c(p$prohibition, p$`odrl:prohibition`)
        if (!is.null(names(prohibs))) prohibs <- list(prohibs)
        for (pr in prohibs) {
          act_val <- if (is.list(pr$action)) pr$action$`@id` else pr$action
          act <- if (is.null(act_val)) "" else tolower(as.character(act_val[1]))
          if (nzchar(act) && grepl("read|select", act, perl = TRUE)) {
            if (!is.null(pr$target)) restricted_cols <<- c(restricted_cols, unlist(pr$target))
            else {
              agg_only <<- TRUE
              min_group <<- max(min_group, 5L)
            }
          }
        }
      }
      if (!is.null(p$permission) || !is.null(p$`odrl:permission`)) {
        perms <- c(p$permission, p$`odrl:permission`)
        if (!is.null(names(perms))) perms <- list(perms)
        for (pm in perms) {
          c_raw <- pm$constraint
          if (is.list(c_raw)) {
            c_list <- if (!is.null(names(c_raw))) list(c_raw) else c_raw
            for (c_obj in c_list) {
              if (is.list(c_obj) && !is.null(c_obj$rightOperand) && is.numeric(c_obj$rightOperand)) {
                min_group <<- max(min_group, as.integer(c_obj$rightOperand))
              }
            }
          }
        }
      }
    }
  }

  inspect_policy(policy)
  if (agg_only) min_group <- max(5L, min_group)

  if (deny) {
    return(list(
      allowed = FALSE,
      policy = "deny",
      min_group_size = min_group,
      reason = "OE3-POLICY-VIOLATION: Access explicitly denied by dataset policy."
    ))
  }
  if (!agg_only && length(restricted_cols) == 0L) {
    return(list(allowed = TRUE, policy = "allow_all", min_group_size = 0L))
  }

  if (is.null(sql_query)) {
    if (agg_only && tolower(action) != "odrl:aggregate") {
      return(list(
        allowed = FALSE,
        policy = "zero_microdata",
        min_group_size = min_group,
        reason = sprintf(
          "OE3-POLICY-VIOLATION: zero_microdata (min_group_size=%d) blocks raw row reads (odrl:read) fail-closed.",
          min_group
        )
      ))
    }
    return(list(allowed = TRUE, policy = "zero_microdata", min_group_size = min_group))
  }

  sanitized <- trimws(.strip_sql_comments_and_literals(sql_query))
  if (grepl("\\bSELECT\\s+(?:DISTINCT\\s+)?\\*", sanitized, ignore.case = TRUE, perl = TRUE)) {
    return(list(
      allowed = FALSE,
      policy = "zero_microdata",
      min_group_size = min_group,
      reason = "OE3-POLICY-VIOLATION: SELECT * is prohibited under zero_microdata."
    ))
  }
  for (col in unique(restricted_cols)) {
    if (grepl(paste0("\\b", col, "\\b"), sanitized, ignore.case = TRUE, perl = TRUE)) {
      return(list(
        allowed = FALSE,
        policy = "zero_microdata",
        min_group_size = min_group,
        reason = sprintf("OE3-POLICY-VIOLATION: Column '%s' is restricted under dataset policy.", col)
      ))
    }
  }

  if (agg_only) {
    has_agg <- grepl("\\b(COUNT|SUM|AVG|MIN|MAX|MEDIAN|STDDEV|VARIANCE|APPROX_COUNT_DISTINCT)\\s*\\(", sanitized, ignore.case = TRUE, perl = TRUE)
    has_group_by <- grepl("\\bGROUP\\s+BY\\b", sanitized, ignore.case = TRUE, perl = TRUE)
    if (!has_agg && !has_group_by) {
      return(list(
        allowed = FALSE,
        policy = "zero_microdata",
        min_group_size = min_group,
        reason = sprintf(
          "OE3-POLICY-VIOLATION: Raw row SQL rejected under zero_microdata (min_group_size=%d). Statistical aggregation required.",
          min_group
        )
      ))
    }
    if (has_group_by) {
      hm <- regexec("\\bHAVING\\b([\\s\\S]*?)(?:\\bORDER\\s+BY\\b|\\bLIMIT\\b|$)", sanitized, ignore.case = TRUE, perl = TRUE)
      h_parts <- regmatches(sanitized, hm)[[1]]
      if (length(h_parts) < 2L) {
        return(list(
          allowed = FALSE,
          policy = "zero_microdata",
          min_group_size = min_group,
          reason = sprintf("OE3-POLICY-VIOLATION: GROUP BY queries require 'HAVING COUNT(*) >= %d'.", min_group)
        ))
      }
      branches <- strsplit(h_parts[2], "(?i)\\bOR\\b", perl = TRUE)[[1]]
      if (length(branches) == 0L) branches <- h_parts[2]
      for (br in branches) {
        cm <- regexec("\\bCOUNT\\s*\\(\\s*(?:\\*|1|[a-zA-Z0-9_.]+)\\s*\\)\\s*>=\\s*(\\d+)", br, ignore.case = TRUE, perl = TRUE)
        c_parts <- regmatches(br, cm)[[1]]
        if (length(c_parts) < 2L) {
          return(list(
            allowed = FALSE,
            policy = "zero_microdata",
            min_group_size = min_group,
            reason = sprintf("OE3-POLICY-VIOLATION: Every HAVING branch must enforce 'COUNT(*) >= %d'.", min_group)
          ))
        }
        k_val <- as.integer(c_parts[2])
        if (is.na(k_val) || k_val < min_group) {
          return(list(
            allowed = FALSE,
            policy = "zero_microdata",
            min_group_size = min_group,
            reason = sprintf(
              "OE3-POLICY-VIOLATION: HAVING COUNT(*) >= %d is below required min_group_size=%d.",
              k_val, min_group
            )
          ))
        }
      }
    }
  }

  list(allowed = TRUE, policy = "zero_microdata", min_group_size = min_group)
}

#' Pure-R bijective W3C + _extras translator across okf, dcat, ckan, datapackage, stac, schema-org
#' @keywords internal
.translate_manifest_pure_r <- function(content, to = "dcat", from = "auto") {
  norm_fmt <- function(f) {
    s <- tolower(trimws(as.character(f)))
    if (s %in% c("okf", "okf-markdown", "md", "markdown")) return("okf")
    if (s %in% c("dcat", "w3c", "w3c-jsonld", "jsonld")) return("dcat")
    if (s == "ckan") return("ckan")
    if (s %in% c("datapackage", "frictionless")) return("datapackage")
    if (s == "stac") return("stac")
    if (s %in% c("schema-org", "schema.org", "schema")) return("schema-org")
    s
  }

  src <- tolower(trimws(as.character(from)))
  if (src == "" || src == "auto") {
    trimmed <- trimws(content)
    if (startsWith(trimmed, "---")) {
      src <- "okf"
    } else {
      parsed <- tryCatch(jsonlite::fromJSON(trimmed, simplifyVector = FALSE), error = function(e) NULL)
      if (is.list(parsed)) {
        if (!is.null(parsed$stac_version)) src <- "stac"
        else if (!is.null(parsed$`@context`) && grepl("schema.org", as.character(parsed$`@context`), fixed = TRUE)) src <- "schema-org"
        else if (!is.null(parsed$`@type`) && tolower(as.character(parsed$`@type`)) == "dataset") src <- "schema-org"
        else if (!is.null(parsed$`@context`) || !is.null(parsed$`@type`)) src <- "dcat"
        else if (!is.null(parsed$extras) || !is.null(parsed$notes) || !is.null(parsed$license_id)) src <- "ckan"
        else if (!is.null(parsed$resources)) src <- "datapackage"
        else src <- "okf"
      } else {
        src <- "okf"
      }
    }
  } else {
    src <- norm_fmt(src)
  }

  tgt <- norm_fmt(to)
  known_okf <- c(
    "type", "title", "description", "resource", "license", "tags", "dimensions",
    "skos", "exact_match", "close_match", "broader", "nature", "status",
    "supersedes", "superseded_by", "stale_after", "sources", "relations",
    "generated", "verified", "freshness", "contracts", "policy", "policies",
    "semantic_fields", "spatial", "temporal", "quality", "lineage", "emitter",
    "attester", "signatures", "_extras", "custom_fields", "resources"
  )

  merge_extras <- function(extras_list, ns, kv) {
    if (!is.list(kv) || length(kv) == 0L) return(extras_list)
    if (is.null(extras_list[[ns]])) extras_list[[ns]] <- list()
    for (k in names(kv)) extras_list[[ns]][[k]] <- kv[[k]]
    extras_list
  }

  dp <- NULL
  if (src == "okf") {
    split_res <- .split_concept_document(content)
    if (!split_res$has_frontmatter) stop("Document lacks valid OKF YAML frontmatter delimiters '---'")
    norm <- .normalize_w3c_frontmatter(.parse_yaml_document(split_res$frontmatter))
    custom_fields <- if (is.list(norm$custom_fields)) norm$custom_fields else list()
    for (k in names(norm)) {
      if (!(k %in% known_okf)) custom_fields[[k]] <- norm[[k]]
    }
    title <- if (!is.null(norm$title)) as.character(norm$title) else "dataset"
    dp <- list(
      id = .slugify(title),
      manifest = list(
        type = if (!is.null(norm$type)) as.character(norm$type) else "dcat:Dataset",
        title = title,
        description = norm$description,
        resource = norm$resource,
        license = norm$license,
        tags = norm$tags,
        dimensions = if (!is.null(norm$dimensions)) norm$dimensions else list(),
        skos = norm$skos,
        nature = norm$nature,
        status = norm$status,
        stale_after = norm$stale_after,
        sources = norm$sources,
        contracts = norm$contracts,
        policy = norm$policy,
        policies = norm$policies,
        semantic_fields = norm$semantic_fields,
        spatial = norm$spatial,
        temporal = norm$temporal,
        quality = norm$quality,
        lineage = if (is.list(norm$lineage)) norm$lineage else list(version = "1.0.0"),
        signatures = norm$signatures,
        `_extras` = if (is.list(norm$`_extras`)) norm$`_extras` else list(),
        custom_fields = custom_fields
      ),
      description = if (!is.null(norm$description)) as.character(norm$description) else "",
      resources = if (is.list(norm$resources)) norm$resources else list(),
      raw_content = trimws(split_res$body)
    )
  } else if (src %in% c("ckan", "datapackage")) {
    ns_key <- if (src == "ckan") "ckan" else "frictionless"
    raw <- jsonlite::fromJSON(content, simplifyVector = FALSE)
    known_dp <- c("name", "id", "title", "notes", "description", "license", "license_id", "version", "keywords", "tags", "resources", "extras", "custom")
    env_known <- c("dimensions", "skos", "spatial", "temporal", "status", "stale_after", "nature", "generated", "verified", "policy", "policies", "signatures", "okf_custom_fields", "_extras")
    id <- if (!is.null(raw$name)) as.character(raw$name) else if (!is.null(raw$id)) as.character(raw$id) else ""
    title <- if (!is.null(raw$title)) as.character(raw$title) else if (id != "") id else "dataset"
    desc <- if (!is.null(raw$description)) as.character(raw$description) else if (!is.null(raw$notes)) as.character(raw$notes) else ""
    lic <- if (!is.null(raw$license)) raw$license else raw$license_id
    extras <- list()
    mf <- list(
      type = "dcat:Dataset",
      nature = "tabular",
      title = title,
      description = if (desc != "") desc else NULL,
      license = lic,
      tags = raw$keywords,
      dimensions = list(),
      lineage = list(version = if (!is.null(raw$version)) as.character(raw$version) else "1.0.0"),
      custom_fields = list()
    )
    for (ek in c("extras", "custom")) {
      env <- raw[[ek]]
      if (is.list(env) && !is.null(names(env))) {
        for (f in c("dimensions", "skos", "spatial", "temporal", "status", "stale_after", "nature", "generated", "verified", "policy", "policies", "signatures")) {
          if (!is.null(env[[f]])) mf[[f]] <- env[[f]]
        }
        if (!is.null(env$okf_custom_fields)) mf$custom_fields <- env$okf_custom_fields
        if (is.list(env$`_extras`)) {
          for (fns in names(env$`_extras`)) extras <- merge_extras(extras, fns, env$`_extras`[[fns]])
        }
        for (k in names(env)) {
          if (!(k %in% env_known)) extras[[ns_key]][[k]] <- env[[k]]
        }
      }
    }
    for (k in names(raw)) {
      if (!(k %in% known_dp)) extras[[ns_key]][[k]] <- raw[[k]]
    }
    if (!is.null(raw$notes) && is.null(raw$description)) extras[[ns_key]]$notes <- raw$notes
    if (!is.null(raw$license_id) && is.null(raw$license)) extras[[ns_key]]$license_id <- raw$license_id
    mf$`_extras` <- extras
    res_list <- if (is.list(raw$resources)) lapply(seq_along(raw$resources), function(idx) {
      r <- raw$resources[[idx]]
      item <- list(
        name = if (!is.null(r$name)) r$name else paste0("resource_", idx),
        path = if (!is.null(r$path)) r$path else if (!is.null(r$url)) r$url else "",
        format = tolower(if (!is.null(r$format)) as.character(r$format) else ""),
        description = r$description,
        bytes = r$bytes,
        hash = if (!is.null(r$hash)) r$hash else r$sha256
      )
      item[!vapply(item, is.null, logical(1))]
    }) else list()
    dp <- list(id = if (id != "") id else .slugify(title), manifest = mf, description = desc, resources = res_list, raw_content = "")
  } else if (src == "dcat") {
    raw <- jsonlite::fromJSON(content, simplifyVector = FALSE)
    known_dcat <- c(
      "@context", "@type", "@id", "dct:title", "dcterms:title", "title",
      "dct:description", "dcterms:description", "description", "dct:license", "dcterms:license", "license",
      "owl:versionInfo", "dct:modified", "dcat:keyword", "dcat:theme", "dct:conformsTo", "dcterms:conformsTo", "dcat:conformsTo",
      "prov:wasDerivedFrom", "prov:qualifiedGeneration", "prov:wasAttributedTo",
      "odrl:hasPolicy", "okf:policies", "okf:nature", "okf:status", "okf:staleAfter",
      "okf:dimensions", "okf:semanticFields", "dct:spatial", "dct:temporal",
      "dqv:hasQualityMeasurement", "prov:wasGeneratedBy", "prov:wasGeneratedByActivity", "okf:signatures",
      "dcat:distribution", "_extras", "okf:customFields"
    )
    title <- as.character(if (!is.null(raw$`dct:title`)) raw$`dct:title` else if (!is.null(raw$`dcterms:title`)) raw$`dcterms:title` else if (!is.null(raw$title)) raw$title else "dataset")
    desc <- as.character(if (!is.null(raw$`dct:description`)) raw$`dct:description` else if (!is.null(raw$`dcterms:description`)) raw$`dcterms:description` else "")
    lic <- if (!is.null(raw$`dct:license`)) raw$`dct:license` else raw$`dcterms:license`
    extras <- if (is.list(raw$`_extras`)) raw$`_extras` else list()
    for (k in names(raw)) {
      if (!(k %in% known_dcat)) extras$dcat[[k]] <- raw[[k]]
    }
    res_list <- if (is.list(raw$`dcat:distribution`)) lapply(seq_along(raw$`dcat:distribution`), function(idx) {
      d <- raw$`dcat:distribution`[[idx]]
      item <- list(
        name = if (!is.null(d$`dcterms:title`)) d$`dcterms:title` else if (!is.null(d$`dct:title`)) d$`dct:title` else paste0("dist_", idx),
        path = if (!is.null(d$`dcat:accessURL`)) d$`dcat:accessURL` else "",
        format = tolower(if (!is.null(d$`dct:format`)) as.character(d$`dct:format`) else ""),
        description = d$`dcterms:description`,
        bytes = d$`dcat:byteSize`,
        hash = d$`spdx:checksum`
      )
      item[!vapply(item, is.null, logical(1))]
    }) else list()
    dp <- list(
      id = .slugify(if (!is.null(raw$`@id`)) raw$`@id` else title),
      manifest = list(
        type = if (!is.null(raw$`@type`)) raw$`@type` else "dcat:Dataset",
        title = title,
        description = if (desc != "") desc else NULL,
        resource = raw$`@id`,
        license = lic,
        tags = raw$`dcat:keyword`,
        dimensions = if (is.list(raw$`okf:dimensions`)) raw$`okf:dimensions` else list(),
        skos = raw$`dcat:theme`,
        contracts = if (!is.null(raw$`dct:conformsTo`)) raw$`dct:conformsTo` else if (!is.null(raw$`dcterms:conformsTo`)) raw$`dcterms:conformsTo` else raw$`dcat:conformsTo`,
        sources = raw$`prov:wasDerivedFrom`,
        policy = raw$`odrl:hasPolicy`,
        policies = raw$`okf:policies`,
        nature = raw$`okf:nature`,
        status = raw$`okf:status`,
        stale_after = raw$`okf:staleAfter`,
        semantic_fields = raw$`okf:semanticFields`,
        spatial = raw$`dct:spatial`,
        temporal = raw$`dct:temporal`,
        quality = raw$`dqv:hasQualityMeasurement`,
        lineage = list(version = if (!is.null(raw$`owl:versionInfo`)) raw$`owl:versionInfo` else "1.0.0"),
        signatures = raw$`okf:signatures`,
        `_extras` = extras,
        custom_fields = if (is.list(raw$`okf:customFields`)) raw$`okf:customFields` else list()
      ),
      description = desc,
      resources = res_list,
      raw_content = ""
    )
  } else if (src == "stac") {
    raw <- jsonlite::fromJSON(content, simplifyVector = FALSE)
    props <- if (is.list(raw$properties)) raw$properties else list()
    id <- if (!is.null(raw$id)) as.character(raw$id) else ""
    title <- as.character(if (!is.null(raw$title)) raw$title else if (!is.null(props$title)) props$title else if (id != "") id else "dataset")
    desc <- as.character(if (!is.null(raw$description)) raw$description else if (!is.null(props$description)) props$description else "")
    extras <- if (is.list(raw$`_extras`)) raw$`_extras` else list()
    stac_props <- list()
    for (pk in names(props)) {
      if (!(pk %in% c("title", "description", "license", "datetime", "start_datetime", "end_datetime"))) {
        stac_props[[pk]] <- props[[pk]]
      }
    }
    if (length(stac_props) > 0L) extras$stac$properties <- stac_props
    for (k in names(raw)) {
      if (!(k %in% c("id", "title", "description", "license", "bbox", "properties", "assets", "_extras"))) {
        extras$stac[[k]] <- raw[[k]]
      }
    }
    dt <- if (!is.null(props$datetime)) props$datetime else props$start_datetime
    res_list <- if (is.list(raw$assets)) lapply(names(raw$assets), function(an) {
      a <- raw$assets[[an]]
      item <- list(name = an, path = if (!is.null(a$href)) a$href else "", format = if (!is.null(a$type)) a$type else "", description = a$description)
      item[!vapply(item, is.null, logical(1))]
    }) else list()
    dp <- list(
      id = if (id != "") id else .slugify(title),
      manifest = list(
        type = "dcat:Dataset",
        nature = "geospatial",
        title = title,
        description = if (desc != "") desc else NULL,
        license = if (!is.null(raw$license)) raw$license else props$license,
        dimensions = list(),
        spatial = if (is.list(raw$bbox) && length(raw$bbox) >= 4L) list(bbox = raw$bbox) else NULL,
        temporal = if (!is.null(dt)) list(start = dt, end = if (!is.null(props$end_datetime)) props$end_datetime else dt) else NULL,
        lineage = list(version = "1.0.0"),
        `_extras` = extras,
        custom_fields = list()
      ),
      description = desc,
      resources = res_list,
      raw_content = ""
    )
  } else if (src == "schema-org") {
    raw <- jsonlite::fromJSON(content, simplifyVector = FALSE)
    title <- as.character(if (!is.null(raw$name)) raw$name else if (!is.null(raw$headline)) raw$headline else "dataset")
    desc <- as.character(if (!is.null(raw$description)) raw$description else "")
    known_so <- c("@context", "@type", "@id", "url", "name", "headline", "description", "license", "keywords", "distribution", "_extras")
    extras <- if (is.list(raw$`_extras`)) raw$`_extras` else list()
    for (k in names(raw)) {
      if (!(k %in% known_so)) extras$schema_org[[k]] <- raw[[k]]
    }
    res_list <- if (is.list(raw$distribution)) lapply(seq_along(raw$distribution), function(idx) {
      d <- raw$distribution[[idx]]
      list(name = if (!is.null(d$name)) d$name else paste0("dist_", idx), path = if (!is.null(d$contentUrl)) d$contentUrl else "", format = if (!is.null(d$encodingFormat)) d$encodingFormat else "")
    }) else list()
    dp <- list(
      id = .slugify(if (!is.null(raw$`@id`)) raw$`@id` else title),
      manifest = list(
        type = "dcat:Dataset",
        title = title,
        description = if (desc != "") desc else NULL,
        resource = if (!is.null(raw$`@id`)) raw$`@id` else raw$url,
        license = raw$license,
        tags = raw$keywords,
        dimensions = list(),
        lineage = list(version = "1.0.0"),
        `_extras` = extras,
        custom_fields = list()
      ),
      description = desc,
      resources = res_list,
      raw_content = ""
    )
  } else {
    stop(sprintf("Unsupported source format '%s'", from))
  }

  mf <- dp$manifest
  if (tgt == "okf") {
    fm <- list(type = mf$type)
    for (k in c("nature", "title", "description", "resource", "license", "tags", "dimensions",
                "skos", "status", "stale_after", "sources", "contracts", "policy", "policies",
                "semantic_fields", "spatial", "temporal", "quality", "lineage", "signatures")) {
      val <- mf[[k]]
      if (!is.null(val)) {
        if (is.list(val) && length(val) == 0L && k != "dimensions") next
        fm[[k]] <- val
      }
    }
    if (length(dp$resources) > 0L) fm$resources <- dp$resources
    if (is.list(mf$`_extras`) && length(mf$`_extras`) > 0L) fm$`_extras` <- mf$`_extras`
    if (is.list(mf$custom_fields)) {
      for (ck in names(mf$custom_fields)) {
        if (is.null(fm[[ck]])) fm[[ck]] <- mf$custom_fields[[ck]]
      }
    }
    body_text <- if (!is.null(dp$raw_content) && nzchar(dp$raw_content)) dp$raw_content else paste0("# ", mf$title, "\n\n", dp$description)
    return(paste0("---\n", .serialize_yaml_document(fm), "\n---\n\n", trimws(body_text), "\n"))
  }

  if (tgt == "dcat") {
    dcat_type <- if (tolower(mf$type) %in% c("", "dataset")) "dcat:Dataset" else if (tolower(mf$type) == "service") "dcat:DataService" else mf$type
    out <- list(
      `@context` = list(
        `@version` = 1.1,
        `@vocab` = "urn:okf:ns:v0.3#",
        okf = "urn:okf:ns:v0.3#",
        dcat = "http://www.w3.org/ns/dcat#",
        dcterms = "http://purl.org/dc/terms/",
        dct = "http://purl.org/dc/terms/",
        prov = "http://www.w3.org/ns/prov#",
        skos = "http://www.w3.org/2004/02/skos/core#",
        odrl = "http://www.w3.org/ns/odrl/2/",
        dpv = "https://w3id.org/dpv#",
        dqv = "http://www.w3.org/ns/dqv#",
        qudt = "http://qudt.org/schema/qudt/",
        owl = "http://www.w3.org/2002/07/owl#",
        schema = "https://schema.org/",
        spdx = "http://spdx.org/rdf/terms#"
      ),
      `@type` = dcat_type,
      `@id` = if (!is.null(mf$resource)) mf$resource else dp$id,
      `dct:title` = mf$title
    )
    desc <- if (nzchar(dp$description)) dp$description else mf$description
    if (!is.null(desc) && nzchar(desc)) out$`dct:description` <- desc
    if (!is.null(mf$license)) out$`dct:license` <- mf$license
    if (!is.null(mf$lineage$version)) out$`owl:versionInfo` <- mf$lineage$version
    if (!is.null(mf$tags) && length(mf$tags) > 0L) out$`dcat:keyword` <- mf$tags
    if (!is.null(mf$skos) && length(mf$skos) > 0L) out$`dcat:theme` <- mf$skos
    if (!is.null(mf$contracts) && length(mf$contracts) > 0L) out$`dct:conformsTo` <- mf$contracts
    if (!is.null(mf$sources) && length(mf$sources) > 0L) out$`prov:wasDerivedFrom` <- mf$sources
    if (!is.null(mf$policy)) out$`odrl:hasPolicy` <- mf$policy
    if (!is.null(mf$policies) && length(mf$policies) > 0L) out$`okf:policies` <- mf$policies
    if (!is.null(mf$nature)) out$`okf:nature` <- mf$nature
    if (!is.null(mf$status)) out$`okf:status` <- mf$status
    if (!is.null(mf$stale_after)) out$`okf:staleAfter` <- mf$stale_after
    if (!is.null(mf$dimensions) && length(mf$dimensions) > 0L) out$`okf:dimensions` <- mf$dimensions
    if (!is.null(mf$semantic_fields) && length(mf$semantic_fields) > 0L) out$`okf:semanticFields` <- mf$semantic_fields
    if (!is.null(mf$spatial)) out$`dct:spatial` <- mf$spatial
    if (!is.null(mf$temporal)) out$`dct:temporal` <- mf$temporal
    if (!is.null(mf$quality)) out$`dqv:hasQualityMeasurement` <- mf$quality
    if (!is.null(mf$custom_fields) && length(mf$custom_fields) > 0L) out$`okf:customFields` <- mf$custom_fields
    if (length(dp$resources) > 0L) {
      out$`dcat:distribution` <- lapply(dp$resources, function(r) {
        dist <- list(`@type` = "dcat:Distribution", `dcterms:title` = r$name)
        if (!is.null(r$description)) dist$`dcterms:description` <- r$description
        if (!is.null(r$format) && nzchar(r$format)) dist$`dct:format` <- tolower(r$format)
        if (!is.null(r$path) && nzchar(r$path)) dist$`dcat:accessURL` <- r$path
        if (!is.null(r$bytes)) dist$`dcat:byteSize` <- r$bytes
        if (!is.null(r$hash)) dist$`spdx:checksum` <- r$hash
        dist
      })
    }
    if (is.list(mf$`_extras`$dcat)) {
      for (k in names(mf$`_extras`$dcat)) {
        if (is.null(out[[k]])) out[[k]] <- mf$`_extras`$dcat[[k]]
      }
    }
    rem_extras <- list()
    for (ns in names(mf$`_extras`)) {
      if (ns != "dcat" && length(mf$`_extras`[[ns]]) > 0L) rem_extras[[ns]] <- mf$`_extras`[[ns]]
    }
    if (length(rem_extras) > 0L) out$`_extras` <- rem_extras
    return(as.character(jsonlite::toJSON(out, auto_unbox = TRUE, pretty = TRUE)))
  }

  if (tgt %in% c("ckan", "datapackage")) {
    target_ns <- if (tgt == "ckan") "ckan" else "frictionless"
    ns_extras <- if (is.list(mf$`_extras`[[target_ns]])) mf$`_extras`[[target_ns]] else list()
    pkg_name <- if (!is.null(ns_extras$name)) ns_extras$name else dp$id
    clean_res <- lapply(dp$resources, function(r) r[!vapply(r, is.null, logical(1))])
    out <- list(name = pkg_name, resources = clean_res)
    if (!is.null(mf$title)) out$title <- mf$title
    desc <- if (nzchar(dp$description)) dp$description else mf$description
    if (!is.null(desc) && nzchar(desc)) out$description <- desc
    if (!is.null(mf$license)) out$license <- mf$license
    if (!is.null(mf$lineage$version)) out$version <- mf$lineage$version
    if (!is.null(mf$tags) && length(mf$tags) > 0L) out$keywords <- mf$tags
    for (k in names(ns_extras)) out[[k]] <- ns_extras[[k]]

    env <- list()
    for (f in c("dimensions", "skos", "spatial", "temporal", "status", "stale_after", "nature", "policy", "policies", "signatures")) {
      if (!is.null(mf[[f]]) && (!(is.list(mf[[f]])) || length(mf[[f]]) > 0L)) env[[f]] <- mf[[f]]
    }
    if (is.list(mf$custom_fields) && length(mf$custom_fields) > 0L) env$okf_custom_fields <- mf$custom_fields
    foreign <- list()
    for (ns in names(mf$`_extras`)) {
      if (ns != target_ns && length(mf$`_extras`[[ns]]) > 0L) foreign[[ns]] <- mf$`_extras`[[ns]]
    }
    if (length(foreign) > 0L) env$`_extras` <- foreign
    out[[if (tgt == "ckan") "extras" else "custom"]] <- env
    return(as.character(jsonlite::toJSON(out, auto_unbox = TRUE, pretty = TRUE)))
  }

  if (tgt == "stac") {
    out <- list(stac_version = "1.0.0", type = "Feature", id = dp$id)
    if (!is.null(mf$spatial$bbox) && length(mf$spatial$bbox) >= 4L) out$bbox <- mf$spatial$bbox
    props <- list(title = mf$title)
    if (nzchar(dp$description)) props$description <- dp$description
    if (!is.null(mf$license)) props$license <- mf$license
    props$datetime <- if (!is.null(mf$temporal$start)) mf$temporal$start else NULL
    if (is.list(mf$`_extras`$stac)) {
      for (k in names(mf$`_extras`$stac)) {
        if (k == "properties" && is.list(mf$`_extras`$stac$properties)) {
          for (pk in names(mf$`_extras`$stac$properties)) props[[pk]] <- mf$`_extras`$stac$properties[[pk]]
        } else {
          out[[k]] <- mf$`_extras`$stac[[k]]
        }
      }
    }
    out$properties <- props
    assets <- list()
    for (r in dp$resources) {
      asset <- list(href = r$path)
      if (!is.null(r$format) && nzchar(r$format)) asset$type <- r$format
      if (!is.null(r$description)) asset$description <- r$description
      assets[[r$name]] <- asset
    }
    out$assets <- assets
    other_ex <- list()
    for (ns in names(mf$`_extras`)) {
      if (ns != "stac" && length(mf$`_extras`[[ns]]) > 0L) other_ex[[ns]] <- mf$`_extras`[[ns]]
    }
    if (length(other_ex) > 0L) out$`_extras` <- other_ex
    return(as.character(jsonlite::toJSON(out, auto_unbox = TRUE, pretty = TRUE, null = "null")))
  }

  if (tgt == "schema-org") {
    out <- list(`@context` = "https://schema.org/", `@type` = "Dataset", name = mf$title)
    out$`@id` <- if (!is.null(mf$resource)) mf$resource else dp$id
    if (nzchar(dp$description)) out$description <- dp$description
    if (!is.null(mf$license)) out$license <- mf$license
    if (!is.null(mf$tags) && length(mf$tags) > 0L) out$keywords <- mf$tags
    if (is.list(mf$`_extras`$schema_org)) {
      for (k in names(mf$`_extras`$schema_org)) out[[k]] <- mf$`_extras`$schema_org[[k]]
    }
    if (length(dp$resources) > 0L) {
      out$distribution <- lapply(dp$resources, function(r) {
        d <- list(`@type` = "DataDownload", name = r$name, contentUrl = r$path)
        if (!is.null(r$format) && nzchar(r$format)) d$encodingFormat <- r$format
        d
      })
    }
    other_ex <- list()
    for (ns in names(mf$`_extras`)) {
      if (ns != "schema_org" && length(mf$`_extras`[[ns]]) > 0L) other_ex[[ns]] <- mf$`_extras`[[ns]]
    }
    if (length(other_ex) > 0L) out$`_extras` <- other_ex
    return(as.character(jsonlite::toJSON(out, auto_unbox = TRUE, pretty = TRUE)))
  }

  stop(sprintf("Unsupported target format '%s'", to))
}

#' Bijectively translate metadata manifests across OKF, W3C DCAT, CKAN, DataPackage, STAC, and Schema.org
#'
#' @param content_or_path Raw UTF-8 manifest string or path to a local manifest file.
#' @param to Target standard ('okf', 'dcat', 'ckan', 'datapackage', 'stac', 'schema-org').
#' @param from Optional source standard ('auto' by default).
#' @return Translated manifest payload as a character string.
#' @export
datamesh_translate <- function(content_or_path, to = "dcat", from = "auto") {
  if (is.null(content_or_path) || !is.character(content_or_path) || !nzchar(content_or_path[1])) {
    stop("content_or_path must be a non-empty string")
  }
  raw_content <- content_or_path[1]
  if (!grepl("\n", raw_content, fixed = TRUE) && file.exists(raw_content)) {
    raw_content <- paste(readLines(raw_content, warn = FALSE, encoding = "UTF-8"), collapse = "\n")
  }

  # 1. Try Go Core C-ABI first
  c_res <- .call_c_abi("DataMeshTranslateManifest", raw_content, from, to)
  if (!is.null(c_res)) {
    if (is.list(c_res) && !is.null(c_res$output)) return(as.character(c_res$output))
    if (is.character(c_res) && length(c_res) == 1L) return(c_res)
  }

  # 2. Pure R Fallback
  .translate_manifest_pure_r(raw_content, to = to, from = from)
}

#' Discover sovereign federated data catalogs
#'
#' @param catalog_url Optional catalog URL or llms.txt endpoint. If omitted, uses default or DATAMESH_CATALOG_URL.
#' @return A list containing catalog title, source_catalogs, and entries data.frame.
#' @export
datamesh_discover <- function(catalog_url = NULL) {
  target_arg <- catalog_url
  if (!is.null(target_arg) && nzchar(trimws(target_arg))) {
    .validate_remote_url_scheme(target_arg)
  }

  # 1. Try Go Core C-ABI first
  c_res <- .call_c_abi("DataMeshDiscoverCatalog", catalog_url)
  if (!is.null(c_res)) return(c_res)

  # 2. Pure R Fallback implementation
  target <- catalog_url
  if (is.null(target) || target == "") {
    target <- Sys.getenv("DATAMESH_CATALOG_URL", .datamesh_env$default_catalog_url)
  }
  .validate_remote_url_scheme(target)

  if (grepl("^https?://", target, ignore.case = TRUE, perl = TRUE) &&
      !grepl("\\.(txt|md|yaml|yml|json)$", strsplit(target, "\\?", perl = TRUE)[[1]][1], ignore.case = TRUE, perl = TRUE)) {
    wk <- .probe_well_known(target)
    if (!is.null(wk) && is.list(wk$catalog) && !is.null(wk$catalog$catalog_url) && nzchar(wk$catalog$catalog_url)) {
      .validate_remote_url_scheme(wk$catalog$catalog_url)
      target <- wk$catalog$catalog_url
    } else {
      target <- paste0(sub("/+$", "", target, perl = TRUE), "/llms.txt")
    }
  }

  lines <- tryCatch({
    readLines(target, warn = FALSE, encoding = "UTF-8")
  }, error = function(e) {
    stop(sprintf("Failed to fetch catalog from '%s': %s", target, e$message))
  })

  title <- "DataMesh Federated Catalog"
  description <- ""
  entries <- list()

  entry_regex <- "^-\\s*\\[(.*?)\\]\\((.*?)\\)(?::\\s*(.*))?$"
  domain_regex <- "\\((?:Dominio|Domain):\\s*([^)]*?)(?:\\.|\\)|Recursos:|Resources:)"

  for (line in lines) {
    line <- trimws(line)
    if (line == "") next
    if (startsWith(line, "# ") && title == "DataMesh Federated Catalog") {
      title <- trimws(substring(line, 3))
      next
    }
    if (startsWith(line, "> ") && description == "") {
      description <- trimws(substring(line, 3))
      next
    }

    if (grepl(entry_regex, line, perl = TRUE)) {
      m <- regexec(entry_regex, line, perl = TRUE)[[1]]
      matches <- regmatches(line, list(m))[[1]]
      item_title <- matches[2]
      raw_uri <- matches[3]
      desc_text <- if (length(matches) >= 4) matches[4] else ""

      resolved_url <- raw_uri
      if (!grepl("^https?://", raw_uri, perl = TRUE)) {
        base_dir <- dirname(target)
        resolved_url <- file.path(base_dir, raw_uri)
      }

      domain_name <- ""
      if (grepl(domain_regex, desc_text, perl = TRUE)) {
        dm <- regexec(domain_regex, desc_text, perl = TRUE)[[1]]
        dmatches <- regmatches(desc_text, list(dm))[[1]]
        if (length(dmatches) >= 2) domain_name <- trimws(dmatches[2])
      }

      clean_desc <- trimws(strsplit(desc_text, "\\((?:Dominio|Domain):", perl = TRUE)[[1]][1])

      entries[[length(entries) + 1]] <- list(
        title = item_title,
        uri = raw_uri,
        resolved_url = resolved_url,
        description = clean_desc,
        domain = domain_name,
        catalog_source = target
      )
    }
  }

  entries_df <- if (length(entries) > 0L) {
    do.call(rbind, lapply(entries, as.data.frame, stringsAsFactors = FALSE))
  } else {
    data.frame(
      title = character(0),
      uri = character(0),
      resolved_url = character(0),
      description = character(0),
      domain = character(0),
      catalog_source = character(0),
      stringsAsFactors = FALSE
    )
  }

  list(
    title = title,
    description = description,
    source_catalogs = list(target),
    entries = entries_df
  )
}

#' Search data products across sovereign catalogs by keyword
#'
#' @param keyword Search keyword matching title, description, or domain.
#' @param catalog_url Optional catalog URL.
#' @return A data.frame of matching catalog entries.
#' @export
datamesh_search <- function(keyword, catalog_url = NULL) {
  # 1. Try Go Core C-ABI
  c_res <- .call_c_abi("DataMeshSearchCatalog", keyword, catalog_url)
  if (!is.null(c_res)) return(as.data.frame(c_res))

  # 2. Pure R Fallback
  cat <- datamesh_discover(catalog_url)
  df <- cat$entries
  if (nrow(df) == 0) return(df)

  kw <- tolower(trimws(keyword))
  matches <- grepl(kw, tolower(df$title), fixed = TRUE) |
             grepl(kw, tolower(df$description), fixed = TRUE) |
             grepl(kw, tolower(df$domain), fixed = TRUE)

  df[matches, , drop = FALSE]
}

#' Resolve and validate an OKF v0.3 W3C YAML-LD Data Product manifest
#'
#' @param uri_or_url Sovereign node URI, local path, or HTTP(S) URL.
#' @return A list representing the validated DataProduct.
#' @export
datamesh_get <- function(uri_or_url) {
  .validate_remote_url_scheme(uri_or_url, allow_sovereign_triad = TRUE)

  # 1. Try Go Core C-ABI
  c_res <- .call_c_abi("DataMeshResolveDataProduct", uri_or_url)
  if (!is.null(c_res)) return(c_res)

  # 2. Pure R Fallback
  target <- trimws(uri_or_url)
  if (!grepl("^https?://", target, ignore.case = TRUE, perl = TRUE) && !file.exists(target)) {
    cat <- datamesh_discover()
    entries <- cat$entries
    if (nrow(entries) > 0) {
      match_row <- entries[tolower(entries$title) == tolower(target) | grepl(tolower(target), tolower(entries$uri), fixed = TRUE), ]
      if (nrow(match_row) > 0) {
        target <- match_row$resolved_url[1]
      }
    }
  }

  if (endsWith(target, "/")) target <- paste0(target, "index.md")
  if (!grepl("\\.(md|yaml|yml|json)$", target, ignore.case = TRUE, perl = TRUE)) target <- paste0(target, "/index.md")
  .validate_remote_url_scheme(target)

  lines <- tryCatch({
    readLines(target, warn = FALSE, encoding = "UTF-8")
  }, error = function(e) {
    stop(sprintf("Failed to resolve Data Product at '%s': %s", target, e$message))
  })

  content <- paste(lines, collapse = "\n")
  split_res <- .split_concept_document(content)

  manifest <- list(type = "dataset", title = uri_or_url, dimensions = list(), lineage = list(version = "1.0.0"))
  description <- ""

  if (split_res$has_frontmatter) {
    description <- trimws(split_res$body)
    norm <- .normalize_w3c_frontmatter(.parse_yaml_document(split_res$frontmatter))
    for (k in names(norm)) manifest[[k]] <- norm[[k]]
    if (is.null(manifest$dimensions)) manifest$dimensions <- list()
    if (is.null(manifest$lineage)) manifest$lineage <- list(version = "1.0.0")
  } else {
    description <- content
  }

  list(
    id = uri_or_url,
    manifest = manifest,
    description = description,
    `_extras` = manifest$`_extras`,
    raw_content = content
  )
}

#' Detect local bundle policy from adjacent index.md if present
#' @keywords internal
.discover_local_policy <- function(resource_uri) {
  if (!is.character(resource_uri) || length(resource_uri) != 1L) return(NULL)
  if (grepl("^https?://", resource_uri, ignore.case = TRUE, perl = TRUE)) return(NULL)
  if (!file.exists(resource_uri)) return(NULL)
  dir_path <- dirname(normalizePath(resource_uri, winslash = "/", mustWork = FALSE))
  for (cand in c(file.path(dir_path, "index.md"), file.path(dirname(dir_path), "index.md"))) {
    if (file.exists(cand)) {
      raw_txt <- paste(readLines(cand, warn = FALSE, encoding = "UTF-8"), collapse = "\n")
      sp <- .split_concept_document(raw_txt)
      if (sp$has_frontmatter) {
        norm <- .normalize_w3c_frontmatter(.parse_yaml_document(sp$frontmatter))
        if (!is.null(norm$policy)) return(norm$policy)
      }
    }
  }
  NULL
}

#' Query tabular resource with optional column filters, limit, and OE3 zero_microdata policy enforcement
#'
#' @param resource_uri Direct HTTP(S) URL, local path, or canonical triad.
#' @param filters Named list or vector of column equality filters.
#' @param limit Maximum rows to return.
#' @param policy Optional policy string or PolicySpec list (e.g. "zero_microdata").
#' @return A data.frame containing the queried dataset.
#' @export
datamesh_query <- function(resource_uri, filters = NULL, limit = NULL, policy = NULL) {
  .validate_remote_url_scheme(resource_uri, allow_sovereign_triad = TRUE)

  effective_policy <- if (!is.null(policy)) policy else .discover_local_policy(resource_uri)
  pol_dec <- .evaluate_policy_access(effective_policy, sql_query = NULL, action = "odrl:read")
  if (!isTRUE(pol_dec$allowed)) {
    stop(pol_dec$reason)
  }

  opts <- list()
  if (!is.null(filters)) opts$filters <- as.list(filters)
  if (!is.null(limit)) opts$limit <- as.integer(limit)
  opts_json <- jsonlite::toJSON(opts, auto_unbox = TRUE)

  # 1. Try Go Core C-ABI
  c_res <- .call_c_abi("DataMeshQueryResource", resource_uri, opts_json)
  if (!is.null(c_res) && !is.null(c_res$columns) && !is.null(c_res$rows)) {
    df <- as.data.frame(do.call(rbind, c_res$rows), stringsAsFactors = FALSE)
    colnames(df) <- c_res$columns
    return(df)
  }

  # 2. Pure R Fallback
  .validate_remote_url_scheme(resource_uri)
  df <- tryCatch({
    read.csv(resource_uri, stringsAsFactors = FALSE, check.names = FALSE)
  }, error = function(e) {
    stop(sprintf("Failed to read tabular resource from '%s': %s", resource_uri, e$message))
  })

  if (!is.null(filters)) {
    for (col_name in names(filters)) {
      match_col <- colnames(df)[tolower(colnames(df)) == tolower(col_name)]
      if (length(match_col) > 0) {
        val <- as.character(filters[[col_name]])
        df <- df[as.character(df[[match_col[1]]]) == val, , drop = FALSE]
      }
    }
  }

  if (!is.null(limit) && limit > 0 && nrow(df) > limit) {
    df <- df[seq_len(limit), , drop = FALSE]
  }

  df
}

#' Execute full ANSI SQL with canonical triads, DuckDB, and OE3 zero_microdata enforcement
#'
#' @param sql_query Full ANSI SQL query referencing tables as 'catalogo:dataset:resource', 'cat/ds/res', or direct URLs.
#' @param table_mapping Optional named list mapping table names to local paths or HTTP(S) URLs.
#' @param policy Optional policy string or PolicySpec list (e.g. "zero_microdata").
#' @return A data.frame with query results.
#' @export
datamesh_sql <- function(sql_query, table_mapping = NULL, policy = NULL) {
  effective_policy <- policy
  if (!is.null(table_mapping)) {
    for (p in unlist(table_mapping)) {
      .validate_remote_url_scheme(p)
      if (is.null(effective_policy)) {
        effective_policy <- .discover_local_policy(p)
      }
    }
  }

  pol_dec <- .evaluate_policy_access(effective_policy, sql_query = sql_query)
  if (!isTRUE(pol_dec$allowed)) {
    stop(pol_dec$reason)
  }

  # 1. Try DuckDB R adapter if available
  if (requireNamespace("duckdb", quietly = TRUE) && requireNamespace("DBI", quietly = TRUE)) {
    con <- DBI::dbConnect(duckdb::duckdb(), dbdir = ":memory:")
    on.exit(DBI::dbDisconnect(con, shutdown = TRUE))

    tryCatch({
      DBI::dbExecute(con, "INSTALL httpfs; LOAD httpfs;")
    }, error = function(e) NULL)

    if (!is.null(table_mapping)) {
      for (tbl_name in names(table_mapping)) {
        p <- table_mapping[[tbl_name]]
        read_expr <- if (grepl("\\.parquet$", p, ignore.case = TRUE, perl = TRUE)) {
          sprintf("read_parquet('%s')", p)
        } else {
          sprintf("read_csv_auto('%s')", p)
        }
        view_sql <- sprintf('CREATE OR REPLACE VIEW "%s" AS SELECT * FROM %s', tbl_name, read_expr)
        DBI::dbExecute(con, view_sql)
      }
    }

    res <- DBI::dbGetQuery(con, sql_query)
    return(res)
  }

  # 2. Try Go Core C-ABI execution
  opts <- list(engine_name = "inmem", table_mapping = as.list(table_mapping))
  c_res <- .call_c_abi("DataMeshExecuteSQL", sql_query, jsonlite::toJSON(opts, auto_unbox = TRUE))
  if (!is.null(c_res) && !is.null(c_res$columns) && !is.null(c_res$rows)) {
    df <- as.data.frame(do.call(rbind, c_res$rows), stringsAsFactors = FALSE)
    colnames(df) <- c_res$columns
    return(df)
  }

  stop("datamesh_sql requires the 'duckdb' R package or compiled 'libdatamesh.so' library.")
}

#' Validate an OKF/ODKF concept document, bundle directory, or canonical triad
#'
#' @param target File path, bundle directory, URL, or canonical triad string.
#' @return A list with fields valid (logical), target (character), total_errors (integer), total_warnings (integer), and issues (list).
#' @export
datamesh_validate <- function(target) {
  c_res <- .call_c_abi("DataMeshValidate", target)
  if (!is.null(c_res) && !is.null(c_res$valid)) {
    return(c_res)
  }

  clean <- gsub("^[\"']|[\"']$", "", trimws(target), perl = TRUE)
  scheme_err <- tryCatch({
    .validate_remote_url_scheme(clean, allow_sovereign_triad = TRUE)
    NULL
  }, error = function(e) e$message)

  if (!is.null(scheme_err)) {
    return(list(
      valid = FALSE,
      target = target,
      total_errors = 1L,
      total_warnings = 0L,
      issues = list(list(code = "OE6-INVALID-SCHEME", severity = "ERROR", message = scheme_err))
    ))
  }

  triad_regex <- paste0(
    "^(?:[a-zA-Z0-9_\\-.]+[:/][a-zA-Z0-9_\\-. ]+(?:[:/][a-zA-Z0-9_\\-. ]+)?",
    "|(?:\"[^\"]+\"|[a-zA-Z0-9_\\-.]+)\\.[a-zA-Z0-9_\\-.]+@[a-zA-Z0-9_\\-.]+",
    "|(?:okf|odkf|datamesh)://[a-zA-Z0-9_\\-./]+",
    "|https?://[^\\s#]+)(?:#[a-zA-Z0-9_\\-./]+)?$"
  )
  is_triad <- grepl(triad_regex, clean, perl = TRUE)
  is_exist <- file.exists(target)
  valid <- is_triad || is_exist

  list(
    valid = valid,
    target = target,
    total_errors = if (valid) 0L else 1L,
    total_warnings = 0L,
    issues = if (valid) list() else list(list(code = "RULE-08-TRIAD-SYNTAX", severity = "ERROR", message = sprintf("Could not validate '%s'", target)))
  )
}

# 1-line ergonomic aliases matching Python / TS naming
dm_discover <- datamesh_discover
dm_search <- datamesh_search
dm_get <- datamesh_get
dm_query <- datamesh_query
dm_sql <- datamesh_sql
dm_validate <- datamesh_validate
dm_translate <- datamesh_translate
