test_that("dm_translate performs bijective W3C + _extras translation across standards", {
  ckan_json <- jsonlite::toJSON(list(
    name = "censo-2024",
    title = "Censo de Población 2024",
    description = "Resultados oficiales INE",
    license_id = "CC-BY-4.0",
    private = FALSE,
    organization_id = "ine-bolivia",
    maintainer_email = "datos@ine.gob.bo",
    keywords = list("demografia", "censo"),
    resources = list(
      list(name = "poblacion", url = "https://ine.gob.bo/pob.parquet", format = "PARQUET", bytes = 4096)
    )
  ), auto_unbox = TRUE)

  okf_md <- dm_translate(as.character(ckan_json), to = "okf", from = "ckan")
  expect_true(grepl("_extras:", okf_md, fixed = TRUE))
  expect_true(grepl("organization_id: ine-bolivia", okf_md, fixed = TRUE))

  dcat_json <- dm_translate(okf_md, to = "dcat", from = "okf")
  dcat_obj <- jsonlite::fromJSON(dcat_json, simplifyVector = FALSE)
  expect_equal(dcat_obj$`@type`, "dcat:Dataset")
  expect_equal(dcat_obj$`_extras`$ckan$organization_id, "ine-bolivia")

  ckan_roundtrip <- jsonlite::fromJSON(dm_translate(dcat_json, to = "ckan", from = "dcat"), simplifyVector = FALSE)
  expect_equal(ckan_roundtrip$organization_id, "ine-bolivia")
  expect_equal(ckan_roundtrip$maintainer_email, "datos@ine.gob.bo")
  expect_equal(ckan_roundtrip$private, FALSE)

  dp_json <- jsonlite::fromJSON(dm_translate(okf_md, to = "datapackage", from = "okf"), simplifyVector = FALSE)
  expect_equal(dp_json$custom$`_extras`$ckan$organization_id, "ine-bolivia")
})

test_that("W3C YAML-LD CURIE normalization works in dm_get and dm_translate", {
  tmp_md <- tempfile(fileext = ".md")
  writeLines(c(
    "---",
    "\"@type\": dcat:Dataset",
    "dcterms:title: Catálogo Hidrológico",
    "dcterms:description: Series oficiales",
    "dcterms:license: CC-BY-4.0",
    "prov:wasDerivedFrom:",
    "  - https://senamhi.gob.bo/raw.csv",
    "odrl:hasPolicy:",
    "  profile: zero_microdata",
    "  min_group_size: 5",
    "dqv:hasQualityMeasurement:",
    "  status: verified",
    "custom_producer_key: preserved_value",
    "---",
    "",
    "# Hidrología"
  ), tmp_md, useBytes = TRUE)

  dp <- dm_get(tmp_md)
  expect_equal(dp$manifest$type, "dcat:Dataset")
  expect_equal(dp$manifest$title, "Catálogo Hidrológico")
  expect_equal(dp$manifest$license, "CC-BY-4.0")
  expect_equal(dp$manifest$sources[[1]], "https://senamhi.gob.bo/raw.csv")
  expect_equal(dp$manifest$policy$profile, "zero_microdata")
  expect_equal(dp$manifest$custom_producer_key, "preserved_value")

  dcat_out <- dm_translate(tmp_md, to = "dcat", from = "okf")
  dcat_obj <- jsonlite::fromJSON(dcat_out, simplifyVector = FALSE)
  expect_equal(dcat_obj$`dct:title`, "Catálogo Hidrológico")
  expect_equal(dcat_obj$`okf:customFields`$custom_producer_key, "preserved_value")
})

test_that(".probe_well_known probes /.well-known/okf.json before /.well-known/datamesh.json", {
  requested <- character(0)
  fake_fetch <- function(url) {
    requested <<- c(requested, url)
    if (endsWith(url, "/.well-known/okf.json")) {
      return(list(status = 404L, body = "Not Found"))
    }
    if (endsWith(url, "/.well-known/datamesh.json")) {
      return(list(
        status = 200L,
        body = jsonlite::toJSON(list(
          schema_version = "0.3.0",
          `@context` = "https://openknowledgeformat.org/ns/v0.3.jsonld",
          catalog = list(name = "fallback", type = "okf", catalog_url = "https://node.example/llms.txt")
        ), auto_unbox = TRUE)
      ))
    }
    list(status = 404L, body = "")
  }

  wk <- datamesh:::.probe_well_known("https://node.example/llms.txt", fetch_fn = fake_fetch)
  expect_equal(requested[1], "https://node.example/.well-known/okf.json")
  expect_equal(requested[2], "https://node.example/.well-known/datamesh.json")
  expect_equal(wk$schema_version, "0.3.0")
})

test_that("OE6 blocks file://, ftp://, and gopher:// schemes", {
  expect_error(datamesh:::.validate_remote_url_scheme("file:///etc/passwd"), "OE6-INVALID-SCHEME")
  expect_error(datamesh:::.validate_remote_url_scheme("ftp://example.com/data.csv"), "OE6-INVALID-SCHEME")
  expect_error(datamesh:::.validate_remote_url_scheme("gopher://example.com/1"), "OE6-INVALID-SCHEME")
  val_rep <- dm_validate("file:///etc/passwd")
  expect_false(val_rep$valid)
  expect_equal(val_rep$issues[[1]]$code, "OE6-INVALID-SCHEME")
})

test_that("OE3 enforces zero_microdata (min_group_size >= 5) fail-closed in dm_query and dm_sql", {
  tmp_csv <- tempfile(fileext = ".csv")
  writeLines(c("departamento,valor", "La Paz,10", "La Paz,20", "La Paz,30", "La Paz,40", "La Paz,50"), tmp_csv)

  expect_error(dm_query(tmp_csv, policy = "zero_microdata"), "OE3-POLICY-VIOLATION")
  expect_error(dm_sql("SELECT * FROM t", list(t = tmp_csv), policy = "zero_microdata"), "OE3-POLICY-VIOLATION")
  expect_error(
    dm_sql("SELECT departamento, COUNT(*) FROM t GROUP BY departamento", list(t = tmp_csv), policy = "zero_microdata"),
    "OE3-POLICY-VIOLATION"
  )
  expect_error(
    dm_sql("SELECT departamento, COUNT(*) FROM t GROUP BY departamento HAVING COUNT(*) >= 3", list(t = tmp_csv), policy = "zero_microdata"),
    "OE3-POLICY-VIOLATION"
  )
  expect_error(
    dm_sql("SELECT departamento, COUNT(*) FROM t GROUP BY departamento HAVING COUNT(*) >= 5 OR 1=1", list(t = tmp_csv), policy = "zero_microdata"),
    "OE3-POLICY-VIOLATION"
  )
  expect_error(
    dm_sql("SELECT * FROM t WHERE departamento = 'COUNT(*) GROUP BY x HAVING COUNT(*) >= 5'", list(t = tmp_csv), policy = "zero_microdata"),
    "OE3-POLICY-VIOLATION"
  )

  # Even if configured with min_group_size < 5, zero_microdata enforces >= 5
  dec <- datamesh:::.evaluate_policy_access(
    list(profile = "zero_microdata", min_group_size = 2),
    sql_query = "SELECT departamento, COUNT(*) FROM t GROUP BY departamento HAVING COUNT(*) >= 4"
  )
  expect_false(dec$allowed)
  expect_equal(dec$min_group_size, 5L)

  dec_ok <- datamesh:::.evaluate_policy_access(
    list(profile = "zero_microdata", min_group_size = 5),
    sql_query = "SELECT departamento, COUNT(*) FROM t GROUP BY departamento HAVING COUNT(*) >= 5"
  )
  expect_true(dec_ok$allowed)
})
