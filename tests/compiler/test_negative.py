"""Negative tests: invalid GPC programs must produce the right diagnostic code
at the right line:column (Gate 5 item 2).

Ground truth: docs/spec/language.md, gpcwindows/gpc/data/diagnostics.json,
gpcwindows/gpc/data/builtins.json and docs/AMBIGUITIES.md. Every (code, line, col)
triple below was captured against the actual compiler output and then checked
against the spec/catalog; see memory/reports/2026-09-24-language-tester-phase5.md
for the few cases where compiler and spec disagreed.
"""
import pytest

from gpcwindows.gpc import compile_source


def check(name, src, code, line, col, bits=32):
    r = compile_source(src, bits=bits)
    hits = [d for d in r.errors if d.code == code]
    assert hits, f"{name}: want {code}, got errors={[d.format() for d in r.errors]}"
    got = (hits[0].span.line, hits[0].span.col)
    assert got == (line, col), f"{name}: want {code} at {line}:{col}, got {got} ({hits[0].message})"


# ---------------------------------------------------------------- lexer (GPC11xx)
LEXER_CASES = [
    ("unterminated_block_comment", "/* comment\nmain { }", "GPC1100", 1, 1, 32),
    ("unterminated_string_eof", 'main { printf(0,0,0,0, "abc); }', "GPC1102", 1, 24, 32),
    ("unterminated_string_newline", 'main { int s; s = "abc\nmain { }', "GPC1103", 1, 19, 32),
    ("bad_hex_escape", 'main { printf(0,0,0,0,"\\xZZ"); }', "GPC1104", 1, 24, 32),
    ("bad_escape_char", 'main { printf(0,0,0,0,"\\q"); }', "GPC1105", 1, 24, 32),
    ("trailing_backslash_escape", 'main { printf(0,0,0,0,"ab\\', "GPC1106", 1, 26, 32),
    ("string_byte_over_255", 'main { printf(0,0,0,0, "caf€"); }', "GPC1115", 1, 28, 32),
    ("dec_16bit_out_of_range", "int a = 40000; main { a = a; }", "GPC1109", 1, 9, 16),
    ("hex_16bit_out_of_range", "int a = 0x10000; main { a = a; }", "GPC1107", 1, 9, 16),
    ("bin_16bit_out_of_range", "int a = 0b11111111111111111; main { a = a; }", "GPC1108", 1, 9, 16),
    ("float_16bit_bad_exponent", "int a = 1.2e; main { a = a; }", "GPC1110", 1, 9, 16),
    ("hex_32bit_out_of_range", "int a = 0x1FFFFFFFF; main { a = a; }", "GPC1111", 1, 9, 32),
    ("bin_32bit_out_of_range", "int a = 0b100000000000000000000000000000000; main { a = a; }", "GPC1112", 1, 9, 32),
    ("dec_32bit_out_of_range", "main { int a; a = 99999999999999999999; }", "GPC1113", 1, 19, 32),
    ("float_32bit_bad_exponent", "int a = 1.2e; main { a = a; }", "GPC1114", 1, 9, 32),
]

# ---------------------------------------------------------------- parser (GPC21xx/22xx)
PARSER_CASES = [
    ("top_level_bad_token", "foo bar;\nmain { }", "GPC2103", 1, 1, 32),
    ("top_level_stray_semicolon", ";\nmain { }", "GPC2108", 1, 1, 32),
    ("define_missing_name", "define = 5;\nmain { }", "GPC2115", 1, 8, 32),
    ("define_missing_equals", "define N 5;\nmain { }", "GPC2114", 1, 10, 32),
    ("enum_trailing_comma", "enum { A, B, };\nmain { }", "GPC2101", 1, 12, 32),
    ("enum_missing_open_brace", "enum A, B };\nmain { }", "GPC2113", 1, 6, 32),
    ("enum_missing_close_brace", "enum { A, B\nmain { }", "GPC2106", 2, 1, 32),
    ("enum_bad_member_name", "enum { 1, B };\nmain { }", "GPC2150", 1, 8, 32),
    ("data_with_braces", "data { 1, 2, 3 };\nmain { }", "GPC2140", 1, 6, 32),
    ("data_missing_open_paren", "data 1, 2, 3;\nmain { }", "GPC2111", 1, 6, 32),
    ("data_empty", "data();\nmain { }", "GPC2141", 1, 1, 32),
    ("data_missing_close_paren", "data(1, 2;\nmain { }", "GPC2104", 1, 10, 32),
    ("const_array_size_in_brackets", "const int8 a[5] = { 1,2,3,4,5 };\nmain { }", "GPC2130", 1, 13, 32),
    ("const_array_too_many_dims", "const int8 a[2][3][4] = {{{1,2,3,4}}};\nmain { }", "GPC2130", 1, 13, 32),
    ("const_array_missing_equals", "const int8 a[];\nmain { }", "GPC2114", 1, 15, 32),
    ("const_array_missing_open_brace", "const int8 a[] = 1, 2, 3;\nmain { }", "GPC2113", 1, 18, 32),
    ("const_array_trailing_comma", "const int8 a[] = { 1, 2, };\nmain { }", "GPC2101", 1, 24, 32),
    ("const_array_bad_separator", "const int8 a[] = { 1 2 };\nmain { }", "GPC2116", 1, 22, 32),
    ("const_array_missing_close_brace", "const int8 a[] = { 1, 2\nmain { }", "GPC2106", 2, 1, 32),
    ("remap_missing_arrow", "remap PS4_CROSS PS4_CIRCLE;\nmain { }", "GPC2102", 1, 17, 32),
    ("int_decl_missing_name", "int ;\nmain { }", "GPC2150", 1, 5, 32),
    ("int_array_missing_close_bracket", "int a[5;\nmain { }", "GPC2105", 1, 8, 32),
    ("combo_missing_name", "combo { }\nmain { }", "GPC2100", 1, 7, 32),
    ("combo_missing_open_brace", "combo c wait(10); }\nmain { }", "GPC2113", 1, 9, 32),
    ("function_missing_name", "function () { }\nmain { }", "GPC2100", 1, 10, 32),
    ("function_missing_open_paren", "function f { }\nmain { }", "GPC2102", 1, 12, 32),
    ("function_bad_param_name", "function f(1) { }\nmain { }", "GPC2181", 1, 12, 32),
    ("function_missing_close_paren", "function f(a, b { }\nmain { }", "GPC2180", 1, 17, 32),
    ("function_missing_open_brace", "function f() wait(1);\nmain { }", "GPC2113", 1, 14, 32),
    ("if_missing_open_paren", "main { if 1) { } }", "GPC2200", 1, 11, 32),
    ("if_missing_close_paren", "main { if (1 { } }", "GPC2201", 1, 14, 32),
    ("while_missing_open_paren", "main { while 1) { } }", "GPC2102", 1, 14, 32),
    ("while_missing_close_paren", "main { while (1 { } }", "GPC2104", 1, 17, 32),
    ("do_while_missing_while", "main { do { } }", "GPC2240", 1, 15, 32),
    ("for_missing_open_paren", "main { for i=0;i<5;i++) { } }", "GPC2250", 1, 12, 32),
    ("for_missing_init_semicolon", "main { for (i=0 i<5; i++) { } }", "GPC2251", 1, 17, 32),
    ("for_missing_cond_semicolon", "main { for (i=0; i<5 i++) { } }", "GPC2252", 1, 22, 32),
    ("for_missing_close_paren", "main { for (i=0; i<5; i++ { } }", "GPC2104", 1, 27, 32),
    ("switch_missing_open_paren", "int i;\nmain { switch i) { case 1: { } } }", "GPC2102", 2, 15, 32),
    ("switch_missing_close_paren", "int i;\nmain { switch (i { case 1: { } } }", "GPC2104", 2, 18, 32),
    ("switch_missing_open_brace", "int i;\nmain { switch (i) case 1: { } }", "GPC2113", 2, 19, 32),
    ("switch_bad_case_keyword", "int i;\nmain { switch (i) { 1: { } } }", "GPC2102", 2, 21, 32),
    ("switch_case_missing_open_brace", "int i;\nmain { switch (i) { case 1: wait(1); } }", "GPC2113", 2, 29, 32),
    ("ternary_missing_colon", "int a;\nmain { a = 1 ? 2 3; }", "GPC2117", 2, 18, 32),
    ("unary_plus_not_allowed", "int a;\nmain { a = +1; }", "GPC2102", 2, 12, 32),
    ("expr_stmt_stray_semicolon", "main { ; }", "GPC2108", 1, 8, 32),
    ("nesting_too_deep", "main { " + "if (1) { " * 205 + "wait(1);" + " }" * 205 + " }", "GPC2255", 1, 908, 32),
]

# ---------------------------------------------------------------- semantic (GPC40xx/51xx, ZLN5xxx)
SEMA_CASES = [
    ("undefined_identifier", "int speed;\nmain {\n    sped = 100;\n}", "GPC4002", 3, 5, 32),
    ("var_decl_inside_main", "main {\n  int x;\n}", "GPC4003", 2, 3, 32),
    ("break_outside_loop", "main { break; }", "GPC4005", 1, 8, 32),
    ("continue_outside_loop", "main { continue; }", "GPC4005", 1, 8, 32),
    ("return_outside_function", "main { return 1; }", "GPC4005", 1, 8, 32),
    ("function_used_as_variable", "int a;\nfunction f() { return 1; }\nmain { a = f; }", "GPC4004", 3, 12, 32),
    ("call_non_function", "int x;\nmain { x(); }", "GPC4004", 2, 8, 32),
    ("invalid_assignment_target", "main { 1 = 2; }", "GPC4007", 1, 8, 32),
    ("combo_called_as_function", "combo c { wait(10); }\nmain { c(); }", "GPC4010", 2, 8, 32),
    ("wait_outside_combo", "main { wait(10); }", "GPC4010", 1, 8, 32),
    ("wait_nested_in_combo_if", "combo c { if (1) { wait(10); } }\nmain { combo_run(c); }", "GPC4010", 1, 20, 32),
    ("combo_self_recursion_via_call", "combo c { call(c); }\nmain { combo_run(c); }", "GPC4015", 1, 11, 32),
    ("combo_circular_call_chain", "combo a { call(b); }\ncombo b { call(a); }\nmain { combo_run(a); }",
     "GPC4016", 1, 7, 32),
    ("const_array_empty", "const int8 a[] = { };\nmain { }", "GPC4017", 1, 18, 32),
    ("const_array_row_size_mismatch", "const int8 a[][] = { {1,2}, {3} };\nmain { }", "GPC4018", 1, 29, 32),
    ("const_array_1d_with_nested_rows", "const int8 a[] = { {1,2},{3,4} };\nmain { }", "GPC4018", 1, 20, 32),
    ("ps5adt_wrong_value_count", "const ps5adt a[] = { { 1,2,3 } };\nmain { }", "GPC4019", 1, 22, 32),
    ("const_array_negative_index", "const int8 a[] = { 1,2,3 };\nmain { set_val(1, a[-1]); }", "GPC4020", 2, 21, 32),
    ("const_array_index_out_of_bounds", "const int8 a[] = { 1,2,3 };\nmain { set_val(1, a[5]); }", "GPC4021", 2, 21, 32),
    ("array_slot_index_below_zero", "int a[3];\nmain { a[-5] = 1; }", "GPC4022", 2, 8, 32),
    ("array_slot_index_past_last_slot", "int a[3];\nmain { a[10] = 1; }", "GPC4023", 2, 8, 32),
    ("string_literal_in_define", 'define N = "abc";\nmain { }', "GPC4029", 1, 12, 32),
    ("sizeof_of_expression", "int a;\nmain { a = sizeof(1+1); }", "GPC4030", 2, 12, 32),
    ("const_array_multidim_used_as_single", "const int8 a[][] = { {1,2},{3,4} };\nint b;\nmain { b = a[0]; }",
     "GPC4031", 3, 12, 32),
    ("conditional_result_unused", "int a;\nmain { a ? 1 : 2; }", "GPC4032", 2, 8, 32),
    ("do_while_never_ending", "main { do { } while(1); }", "GPC4026", 1, 8, 32),
    ("for_never_ending", "main { for (;;) { } }", "GPC4028", 1, 8, 32),
    ("function_name_conflicts_builtin", "function combo_run(x) { return; }\nmain { }", "GPC4001", 1, 10, 32),
    ("function_conflicts_builtin_different_behavior",
     "function min(a) { return a; }\nint x;\nmain { x = min(1); }", "GPC4025", 1, 10, 32),
    ("duplicate_parameter_name", "function f(a, a) { return a; }\nint x;\nmain { x = f(1,2); }", "GPC4000", 1, 15, 32),
    ("combo_run_arg_not_combo_name", "main { combo_run(1+1); }", "GPC4009", 1, 18, 32),
    ("combo_run_arg_is_a_variable", "int c;\nmain { combo_run(c); }", "GPC4009", 2, 18, 32),
    ("addr_of_plain_variable", "int a, b;\nmain { b = addr(a); }", "GPC5126", 2, 17, 32),
    ("index_of_non_named_expression", "int a, b;\nmain { b = (a+1)[0]; }", "GPC4006", 2, 13, 32),
    ("two_main_sections_16bit", "main { }\nmain { }", "GPC4000", 2, 1, 16),
    ("builtin_func_name_as_var_16bit", "int set_val;\nmain { set_val = 1; }", "GPC4001", 1, 5, 16),
    ("division_by_zero_constant", "int a;\nmain { a = 5 % 0; }", "ZLN5001", 2, 12, 32),
    ("compound_division_by_zero_constant", "int a;\nmain { a /= 0; }", "ZLN5001", 2, 8, 32),
    ("call_to_undefined_function", "main { nope_func(); }", "GPC5128", 1, 8, 32),
    ("call_to_removed_legacy_function", "main { get_mk(1,2,3); }", "ZLN5002", 1, 8, 32),
    ("call_to_non_zen_function_32bit", "main { output_protocol(1); }", "ZLN5002", 1, 8, 32),
    ("incdec_of_non_lvalue", "main { (1+1)++; }", "GPC5111", 1, 9, 32),
    ("define_value_not_constant", "int x;\ndefine N = x;\nmain { }", "GPC5102", 2, 12, 32),
    ("array_size_not_constant", "int n;\nint a[n];\nmain { }", "GPC5103", 2, 7, 32),
    ("array_size_negative", "int a[-5];\nmain { }", "GPC5123", 1, 7, 32),
    ("array_too_large_for_device", "int a[100000];\nmain { }", "GPC5143", 1, 5, 32),
    ("sizeof_unsupported_type", "int a;\nmain { a = sizeof(int24); }", "GPC5113", 2, 12, 32),
    ("string_literal_in_expression", 'int a;\nmain { a = "x"; }', "GPC5106", 2, 12, 32),
    ("const_array_value_out_of_range", "const int8 a[] = { 200 };\nmain { set_val(1, a[0]); }", "GPC5114", 1, 20, 32),
    ("function_inconsistent_return",
     "int a;\nfunction f() { if (1) { return 1; } return; }\nmain { a = f(); }", "GPC5125", 2, 10, 32),
    ("void_function_used_as_value", "function f() { return; }\nint a;\nmain { a = f(); }", "GPC5134", 3, 12, 32),
    ("expression_with_no_effect", "int a;\nmain { a + 1; }", "GPC5145", 2, 8, 32),
    ("case_value_not_constant", "int x, y;\nmain { switch (x) { case y: { } } }", "GPC5138", 2, 26, 32),
    ("duplicate_case_value", "int x;\nmain { switch (x) { case 1: { } case 1: { } } }", "GPC5139", 2, 38, 32),
    ("image_data_size_mismatch", "const image a[] = { { 3, 3, 1, 2, 3 } };\nmain { }", "GPC5116", 1, 21, 32),
]

# ---------------------------------------------------------------- builtin argument counts / hard ranges
BUILTIN_CASES = [
    ("set_val_too_few_args", "main { set_val(1); }", "GPC5130", 1, 8, 32),
    ("set_val_too_many_args", "main { set_val(1,2,3); }", "GPC5130", 1, 8, 32),
    ("get_ptime_missing_arg", "int x;\nmain { x = get_ptime(); }", "GPC5130", 2, 12, 32),
    ("get_brtime_extra_arg", "int x;\nmain { x = get_brtime(PS4_CROSS, 1); }", "GPC5130", 2, 12, 32),
    ("wait_missing_arg", "combo c { wait(); }\nmain { combo_run(c); }", "GPC5130", 1, 11, 32),
    ("wait_extra_arg", "combo c { wait(1,2); }\nmain { combo_run(c); }", "GPC5130", 1, 11, 32),
    ("vm_tctrl_outside_hard_range", "main { vm_tctrl(999); }", "GPC5153", 1, 17, 32),
    ("wait_duration_outside_hard_range", "combo c { wait(-1); }\nmain { combo_run(c); }", "GPC5132", 1, 16, 32),
    ("ps4_touchpad_arg_not_constant", "int x;\nmain { ps4_touchpad(x); }", "GPC5131", 2, 21, 32),
]

# ---------------------------------------------------------------- combined table
ALL_ERROR_CASES = LEXER_CASES + PARSER_CASES + SEMA_CASES + BUILTIN_CASES


@pytest.mark.parametrize("name,src,code,line,col,bits", ALL_ERROR_CASES, ids=[c[0] for c in ALL_ERROR_CASES])
def test_negative(name, src, code, line, col, bits):
    check(name, src, code, line, col, bits)


def test_negative_case_count():
    # Gate 5 item 2 requires at least 110 table-driven negative cases.
    assert len(ALL_ERROR_CASES) >= 110


def test_multiple_errors_reported_in_one_file():
    r = compile_source("main { a = ; b = ; }\ncombo { }\n")
    codes = [(d.code, d.span.line, d.span.col) for d in r.errors]
    assert ("GPC2102", 1, 12) in codes
    assert ("GPC2102", 1, 18) in codes
    assert ("GPC2100", 2, 7) in codes
    assert len(r.errors) >= 3


# ---------------------------------------------------------------- BUG: compiler disagrees with spec/catalog
# Recursion is intentionally a warning (GPC6036), never an error: LEG/Z say
# "not supported", ZL and docs/AMBIGUITIES.md AL-003/D-021 say "accepted with
# a stack warning". No compiler bug here; nothing to xfail.


# ================================================================== warnings
# A handful of programs that must compile OK (result.ok) while emitting a
# specific warning. Kept separate: these are not error cases.
WARNING_CASES = [
    ("assignment_in_condition", "int a;\nmain { if (a = 1) { } }", "GPC6014", 2, 12, 32),
    ("unreachable_code_after_return",
     "int a;\nfunction f() { return; a = 1; }\nmain { f(); }", "GPC3004", 2, 24, 32),
    ("switch_case_fallthrough",
     "int x, y;\nmain { switch (x) { case 1: { y = 1; } case 2: { y = 2; } } }", "GPC6018", 2, 21, 32),
    ("postfix_increment_in_return",
     "int a;\nfunction f() { return a++; }\nmain { a = f(); }", "GPC6029", 2, 23, 32),
    ("wait_duration_below_recommended", "combo c { wait(5); }\nmain { combo_run(c); }", "GPC6010", 1, 16, 32),
]


@pytest.mark.parametrize("name,src,code,line,col,bits", WARNING_CASES, ids=[c[0] for c in WARNING_CASES])
def test_warning_compiles_with_expected_warning(name, src, code, line, col, bits):
    r = compile_source(src, bits=bits)
    assert r.ok, f"{name}: expected successful compile, got errors={[d.format() for d in r.errors]}"
    hits = [d for d in r.warnings if d.code == code]
    assert hits, f"{name}: want warning {code}, got={[d.format() for d in r.diagnostics]}"
    got = (hits[0].span.line, hits[0].span.col)
    assert got == (line, col), f"{name}: want {code} at {line}:{col}, got {got}"
