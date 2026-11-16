from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from jumbo_helper import Checker
from jumbo_helper.fast import FastChecker


class FastTests(unittest.TestCase):
    def test_definition_and_call_with_same_name_are_distinguished(self):
        from jumbo_helper.compiler import compile_group
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            (root/'types.h').write_text('#pragma once\nstruct Type {}; struct Object {static int Method(int);};\n')
            a,b=root/'a.cpp',root/'b.cpp'
            a.write_text('#include "types.h"\n#define Method Type\n')
            b.write_text('#include "types.h"\nint Object::Method(int value){return value;}\nint f(){return Object::Method(2);}\n')
            checker=Checker();checker.prepare([a,b]);fast=FastChecker(checker)
            for group,expected in [([a,b],'fail'),([b,a],'pass')]:
                self.assertEqual(fast.check_status(group),expected)
                self.assertEqual(compile_group(group,['clang++','-std=c++17','-c','{source}','-o','{object}']).status,expected)

    def test_existing_numeric_header_macro_is_not_a_new_declaration_collision(self):
        from jumbo_helper.compiler import compile_group
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            (root/'constants.h').write_text('#pragma once\n#define LIMIT 7\n')
            a,b=root/'a.cpp',root/'b.cpp'
            a.write_text('#include "constants.h"\n')
            b.write_text('#include "constants.h"\nint f(int value){return value * LIMIT;}\n')
            checker=Checker();checker.prepare([a,b]);fast=FastChecker(checker)
            self.assertEqual(fast.check_status([a,b]),'pass')
            self.assertEqual(compile_group([a,b],['clang++','-std=c++17','-c','{source}','-o','{object}']).status,'pass')

    def test_consistently_renamed_method_definition_is_valid(self):
        from jumbo_helper.compiler import compile_group
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            (root/'types.h').write_text('#pragma once\nstruct Type {}; struct Object {void Method(int);};\n')
            a,b=root/'a.cpp',root/'b.cpp'
            a.write_text('#define Method Type\n#include "types.h"\n')
            b.write_text('#include "types.h"\nvoid Object::Method(int value){}\n')
            checker=Checker();checker.prepare([a,b]);fast=FastChecker(checker)
            self.assertEqual(fast.check_status([a,b]),'pass')
            self.assertEqual(compile_group([a,b],['clang++','-std=c++17','-c','{source}','-o','{object}']).status,'pass')

    def test_local_constructor_name_does_not_hide_type_in_another_function(self):
        from jumbo_helper.compiler import compile_group
        fast,p=self.prepare(['#define Point Type\nint apple;',
            'struct Type {}; struct Value {Value(int);}; void first(Type&); void second(){Value Point(1);}\n'])
        self.assertEqual(fast.check_status(p),'pass')
        self.assertEqual(compile_group(p,['clang++','-std=c++17','-c','{source}','-o','{object}']).status,'pass')

    def test_macros_collapse_parameter_and_outermost_local(self):
        from jumbo_helper.compiler import compile_group
        for body,expected in [('int Local=2;','fail'),('{int Local=2;}','pass')]:
            fast,p=self.prepare(['#define Argument Same\n#define Local Same\nint apple;',
                                f'void f(int Argument){{{body}}}'])
            self.assertEqual(fast.check_status(p),expected)
            self.assertEqual(compile_group(p,['clang++','-std=c++17','-c','{source}','-o','{object}']).status,expected)

    def test_guarded_header_static_variable_collides_with_main_definition(self):
        from jumbo_helper.compiler import compile_group
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            (root/'constants.h').write_text('#pragma once\nstatic double step=0.1;\n')
            a,b=root/'a.cpp',root/'b.cpp'
            a.write_text('#include "constants.h"\n');b.write_text('static double step=0.2;\n')
            checker=Checker();checker.prepare([a,b]);fast=FastChecker(checker)
            for group in [[a,b],[b,a]]:
                self.assertEqual(fast.check_status(group),'fail')
                self.assertEqual(compile_group(group,['clang++','-std=c++17','-c','{source}','-o','{object}']).status,'fail')

    def test_macro_parameter_hides_type_only_for_later_parameters(self):
        from jumbo_helper.compiler import compile_group
        for name,expected in [('First','fail'),('Second','pass')]:
            fast,p=self.prepare([f'#define {name} Type\nint apple;',
                'struct Type {}; void f(const Type& First, const Type& Second);'])
            self.assertEqual(fast.check_status(p),expected)
            self.assertEqual(compile_group(p,['clang++','-std=c++17','-c','{source}','-o','{object}']).status,expected)

    def test_object_call_macro_corrupts_qualified_member_call(self):
        from jumbo_helper.compiler import compile_group
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            (root/'types.h').write_text('#pragma once\nstruct Object {static int Method(int);};\n')
            a,b=root/'a.cpp',root/'b.cpp'
            a.write_text('#include "types.h"\n#define Box(T) T\n#define Method Box(int)\n')
            b.write_text('#include "types.h"\nint f(){return Object::Method(2);}\n')
            checker=Checker();checker.prepare([a,b]);fast=FastChecker(checker)
            for group,expected in [([a,b],'fail'),([b,a],'pass')]:
                self.assertEqual(fast.check_status(group),expected)
                self.assertEqual(compile_group(group,['clang++','-std=c++17','-c','{source}','-o','{object}']).status,expected)

    def test_function_macro_arity_leaks_from_header(self):
        from jumbo_helper.compiler import compile_group
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            (root/'macros.h').write_text('#pragma once\n#define lower(a,b) ((a)<(b)?(a):(b))\n')
            a,b=root/'a.cpp',root/'b.cpp'
            a.write_text('#include "macros.h"\n')
            b.write_text('int lower(int); int f(){return lower(2);}\n')
            checker=Checker();checker.prepare([a,b]);fast=FastChecker(checker)
            for group,expected in [([a,b],'fail'),([b,a],'pass')]:
                self.assertEqual(fast.check_status(group),expected)
                self.assertEqual(compile_group(group,['clang++','-std=c++17','-c','{source}','-o','{object}']).status,expected)

    def test_unguarded_header_static_variable_definitions_collide(self):
        from jumbo_helper.compiler import compile_group
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            (root/'one.h').write_text('static const double step=0.1;\n')
            (root/'two.h').write_text('static const double step=0.2;\n')
            a,b=root/'a.cpp',root/'b.cpp'
            a.write_text('#include "one.h"\n');b.write_text('#include "two.h"\n')
            checker=Checker();checker.prepare([a,b]);fast=FastChecker(checker)
            self.assertEqual(fast.check_status([a,b]),'fail')
            self.assertEqual(compile_group([a,b],['clang++','-std=c++17','-c','{source}','-o','{object}']).status,'fail')

    def test_macros_collapse_distinct_parameter_names(self):
        from jumbo_helper.compiler import compile_group
        for declaration,expected in [('void f(int First,int Second);','fail'),
                                     ('void f(int First); void g(int Second);','pass')]:
            fast,p=self.prepare(['#define First Same\n#define Second Same\nint apple;',declaration])
            self.assertEqual(fast.check_status(p),expected)
            self.assertEqual(compile_group(p,['clang++','-std=c++17','-c','{source}','-o','{object}']).status,expected)

    def test_member_field_macro_hides_out_of_class_parameter_type(self):
        from jumbo_helper.compiler import compile_group
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            (root/'types.h').write_text('#pragma once\nstruct Type {}; struct Object {void f(const Type&);\nType Field;\n};\n')
            a,b=root/'a.cpp',root/'b.cpp'
            a.write_text('#define Field Type\nint apple;')
            b.write_text('#include "types.h"\nvoid Object::f(const Type& value) {}\n')
            checker=Checker();checker.prepare([a,b]);fast=FastChecker(checker)
            for group,expected in [([a,b],'fail'),([b,a],'pass')]:
                self.assertEqual(fast.check_status(group),expected)
                self.assertEqual(compile_group(group,['clang++','-std=c++17','-c','{source}','-o','{object}']).status,expected)

    def test_macro_type_reference_parameter_name_is_replaced(self):
        from jumbo_helper.compiler import compile_group
        fast,p=self.prepare(['#define Item Type(int)\nint apple;',
            '#define Type(T) T\nvoid f(const Type(int)& Item);'])
        for group,expected in [(p,'fail'),(list(reversed(p)),'pass')]:
            self.assertEqual(fast.check_status(group),expected)
            self.assertEqual(compile_group(group,['clang++','-std=c++17','-c','{source}','-o','{object}']).status,expected)

    def test_renamed_method_hides_type_in_template_argument(self):
        from jumbo_helper.compiler import compile_group
        fast,p=self.prepare(['#define Value Type\nint apple;',
            'struct Type {}; template<class T> struct Box {}; struct Object {void Value(); Box<Type> field;};'])
        for group,expected in [(p,'fail'),(list(reversed(p)),'pass')]:
            self.assertEqual(fast.check_status(group),expected)
            self.assertEqual(compile_group(group,['clang++','-std=c++17','-c','{source}','-o','{object}']).status,expected)

    def test_object_call_macro_corrupts_template_parameter(self):
        from jumbo_helper.compiler import compile_group
        fast,p=self.prepare(['template<class T> struct Box {};\n#define Handle(T) Box<T>\n#define Item Handle(int)\n', 'template<class Item> struct List {};'])
        for group,expected in [(p,'fail'),(list(reversed(p)),'pass')]:
            self.assertEqual(fast.check_status(group),expected)
            self.assertEqual(compile_group(group,['clang++','-std=c++17','-c','{source}','-o','{object}']).status,expected)

    def test_type_alias_macro_corrupts_member_call(self):
        from jumbo_helper.compiler import compile_group
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            (root/'types.h').write_text('#pragma once\nstruct Type {}; struct Object {int Value();};\n')
            a,b=root/'a.cpp',root/'b.cpp'
            a.write_text('#include "types.h"\n#define Value Type\n')
            b.write_text('#include "types.h"\nint f(Object& o){return o.Value();}\n')
            checker=Checker();checker.prepare([a,b]);fast=FastChecker(checker)
            for group,expected in [([a,b],'fail'),([b,a],'pass')]:
                self.assertEqual(fast.check_status(group),expected)
                self.assertEqual(compile_group(group,['clang++','-std=c++17','-c','{source}','-o','{object}']).status,expected)

    def test_numeric_macro_leaks_from_header(self):
        from jumbo_helper.compiler import compile_group
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            (root/'constants.h').write_text('#pragma once\n#define OFFSET 7\n')
            a,b=root/'a.cpp',root/'b.cpp'
            a.write_text('#include "constants.h"\n')
            b.write_text('int OFFSET;\n')
            checker=Checker();checker.prepare([a,b]);fast=FastChecker(checker)
            for group,expected in [([a,b],'fail'),([b,a],'pass')]:
                self.assertEqual(fast.check_status(group),expected)
                self.assertEqual(compile_group(group,['clang++','-std=c++17','-c','{source}','-o','{object}']).status,expected)

    def test_macro_renames_typedef_to_another_existing_tag(self):
        from jumbo_helper.compiler import compile_group
        for target, expected in [('Other', 'fail'), ('Surface', 'pass')]:
            fast,p=self.prepare(['struct Surface {};\n#define Placeholder Surface\n',
                                 f'struct Other {{}}; typedef {target} Placeholder;' if target=='Other' else
                                 'struct Surface; typedef Surface Placeholder;'])
            self.assertEqual(fast.check_status(p), expected)
            self.assertEqual(compile_group(p,['clang++','-std=c++17','-c','{source}','-o','{object}']).status,expected)

    def test_macro_renamed_global_variable_hides_type_in_later_source(self):
        from jumbo_helper.compiler import compile_group
        fast,p=self.prepare(['#define Point Vec\nint apple;', 'static int Point[1]={0};',
                             'struct Vec {}; Vec* f();'])
        command=['clang++','-std=c++17','-c','{source}','-o','{object}']
        for group,expected in [(p,'fail'),([p[1],p[2],p[0]],'pass')]:
            self.assertEqual(fast.check_status(group),expected)
            self.assertEqual(compile_group(group,command).status,expected)

    def test_elaborated_type_use_survives_global_variable_with_same_name(self):
        from jumbo_helper.compiler import compile_group
        fast,p=self.prepare(['int Vec;', 'struct Vec {}; struct Vec* f();'])
        self.assertEqual(fast.check_status(p),'pass')
        self.assertEqual(compile_group(p,['clang++','-std=c++17','-c','{source}','-o','{object}']).status,'pass')

    def test_fundamental_return_alias_matches_declaration(self):
        fast,p=self.prepare(['using Count=int; Count f();','int f();'])
        self.assertEqual(fast.check_status(p),'pass')
        self.assertEqual(fast.check_status(list(reversed(p))),'pass')

    def test_unguarded_body_inside_guarded_wrapper_is_not_repeated(self):
        from jumbo_helper.compiler import compile_group
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            (root/'body.gxx').write_text('inline int helper(){return 1;}\n')
            (root/'wrapper.h').write_text('#pragma once\n#include "body.gxx"\n')
            a,b,c=[root/name for name in ['a.cpp','b.cpp','c.cpp']]
            a.write_text('#include "wrapper.h"\n');b.write_text('#include "wrapper.h"\n');c.write_text('#include "body.gxx"\n')
            checker=Checker();checker.prepare([a,b,c]);fast=FastChecker(checker)
            command=['clang++','-std=c++17','-c','{source}','-o','{object}']
            for group,expected in [([a,b],'pass'),([a,c],'fail'),([c,a],'fail')]:
                self.assertEqual(fast.check_status(group),expected)
                self.assertEqual(compile_group(group,command).status,expected)

    def test_distinct_out_of_class_static_definitions_keep_class_scope(self):
        from jumbo_helper.compiler import compile_group
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            (root/'types.h').write_text('#pragma once\nstruct A {static int id;}; struct B {static int id;};\n')
            a,b=root/'a.cpp',root/'b.cpp'
            a.write_text('#include "types.h"\nint A::id=1;')
            b.write_text('#include "types.h"\nint B::id=2;')
            checker=Checker();checker.prepare([a,b]);fast=FastChecker(checker)
            self.assertEqual(fast.check_status([a,b]),'pass')
            self.assertEqual(compile_group([a,b],['clang++','-std=c++17','-c','{source}','-o','{object}']).status,'pass')

    def test_repeated_unguarded_header_definition_is_not_deduplicated(self):
        from jumbo_helper.compiler import compile_group
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);(root/'shared.gxx').write_text('inline int helper(){return 1;}\n')
            paths=[root/'a.cpp',root/'b.cpp']
            for p in paths:p.write_text('#include "shared.gxx"\n')
            checker=Checker();checker.prepare(paths);fast=FastChecker(checker)
            self.assertEqual(fast.check_status(paths),'fail')
            self.assertEqual(compile_group(paths,['clang++','-std=c++17','-c','{source}','-o','{object}']).status,'fail')

    def test_identifier_macro_can_capture_a_constructed_type(self):
        from jumbo_helper.compiler import compile_group
        fast,p=self.prepare(['#define Point Vec\nint apple;',
                             'struct Vec {explicit Vec(int){}}; void f(){int Point=0; Vec(1);}'])
        self.assertEqual(fast.check_status(p),'fail')
        self.assertEqual(compile_group(p,['clang++','-std=c++17','-c','{source}','-o','{object}']).status,'fail')

    def test_numeric_macro_declaration_collision_and_undef(self):
        from jumbo_helper.compiler import compile_group
        fast,p=self.prepare(['#define P 53\nint apple;', 'void f(int P){}', '#undef P\nint other;'])
        command=['clang++','-std=c++17','-c','{source}','-o','{object}']
        for group,expected in [(p[:2],'fail'),(list(reversed(p[:2])),'pass'),([p[0],p[2],p[1]],'pass')]:
            self.assertEqual(fast.check_status(group),expected)
            self.assertEqual(fast.check(group).status,expected)
            self.assertEqual(compile_group(group,command).status,expected)

    def test_numeric_macro_skips_already_included_header(self):
        from jumbo_helper.compiler import compile_group
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            (root/'api.h').write_text('#pragma once\nvoid f(int P);\n')
            a,b,c=[root/name for name in ['a.cpp','b.cpp','c.cpp']]
            a.write_text('#define P 53\nint apple;')
            b.write_text('#include "api.h"\n')
            c.write_text('#include "api.h"\n')
            checker=Checker();checker.prepare([a,b,c]);fast=FastChecker(checker)
            for group,expected in [([a,b],'fail'),([c,a,b],'pass')]:
                self.assertEqual(fast.check_status(group),expected)
                self.assertEqual(compile_group(group,['clang++','-std=c++17','-c','{source}','-o','{object}']).status,expected)

    def test_pointer_parameter_fundamental_alias_is_not_an_overload(self):
        from jumbo_helper.compiler import compile_group
        fast,p=self.prepare(['using Real=double; static int compare(const Real*){return 0;}',
                             'static int compare(const double*){return 1;}'])
        self.assertEqual(fast.check_status(p),'fail')
        self.assertEqual(compile_group(p,['clang++','-std=c++17','-c','{source}','-o','{object}']).status,'fail')

    def test_qualified_nested_classes_are_not_global_tags(self):
        from jumbo_helper.compiler import compile_group
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            paths=[]
            for name in ['A','B']:
                (root/(name+'.h')).write_text(f'#pragma once\nstruct {name} {{class sentry;}};\nclass {name}::sentry {{}};\n')
                p=root/(name+'.cpp');p.write_text(f'#include "{name}.h"\n');paths.append(p)
            checker=Checker();checker.prepare(paths);fast=FastChecker(checker)
            self.assertEqual(fast.check_status(paths),'pass')
            self.assertEqual(compile_group(paths,['clang++','-std=c++17','-c','{source}','-o','{object}']).status,'pass')

    def test_distinct_class_static_members_in_headers_are_not_global_collisions(self):
        from jumbo_helper.compiler import compile_group
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ['A', 'B']:
                (root/(name+'.h')).write_text(f'#pragma once\nstruct {name} {{static int id;}};\ninline int {name}::id=0;\n')
            a,b = root/'a.cpp',root/'b.cpp'
            a.write_text('#include "A.h"\n#include "B.h"\n')
            b.write_text('#include "B.h"\n')
            checker=Checker();checker.prepare([a,b]);fast=FastChecker(checker)
            self.assertEqual(fast.check_status([a]),'pass')
            self.assertEqual(fast.check_status([a,b]),'pass')
            self.assertEqual(compile_group([a,b],['clang++','-std=c++17','-c','{source}','-o','{object}']).status,'pass')

    def test_header_collision_respects_order_and_third_source_guard(self):
        from jumbo_helper.compiler import compile_group
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root/'a.h').write_text('#ifndef A_H\n#define A_H\ninline int collision(){return 1;}\n#endif\n')
            (root/'b.h').write_text('#ifndef B_H\n#define B_H\n#ifndef A_H\ninline int collision(){return 2;}\n#endif\n#endif\n')
            a,b,c = [root/name for name in ['a.cpp','b.cpp','c.cpp']]
            a.write_text('#include "a.h"\n');b.write_text('#include "b.h"\n');c.write_text('#include "a.h"\n')
            checker=Checker();checker.prepare([a,b,c]);fast=FastChecker(checker)
            command=['clang++','-std=c++17','-c','{source}','-o','{object}']
            for group,expected in [([a,b],'pass'),([b,a],'fail'),([c,b,a],'pass'),([a,c],'pass')]:
                self.assertEqual(compile_group(group,command).status,expected)
                self.assertEqual(fast.check(group).status,expected)
                self.assertEqual(fast.check_status(group),expected)

    def test_header_type_collision_respects_order_and_third_source_guard(self):
        from jumbo_helper.compiler import compile_group
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root/'a.h').write_text('#ifndef A_H\n#define A_H\nstruct Collision {int x;};\n#endif\n')
            (root/'b.h').write_text('#ifndef B_H\n#define B_H\n#ifndef A_H\nstruct Collision {double x;};\n#endif\n#endif\n')
            a,b,c = [root/name for name in ['a.cpp','b.cpp','c.cpp']]
            a.write_text('#include "a.h"\n');b.write_text('#include "b.h"\n');c.write_text('#include "a.h"\n')
            checker=Checker();checker.prepare([a,b,c]);fast=FastChecker(checker)
            command=['clang++','-std=c++17','-c','{source}','-o','{object}']
            for group,expected in [([a,b],'pass'),([b,a],'fail'),([c,b,a],'pass'),([a,c],'pass')]:
                self.assertEqual(compile_group(group,command).status,expected)
                self.assertEqual(fast.check(group).status,expected)
                self.assertEqual(fast.check_status(group),expected)

    def prepare(self, codes):
        directory=tempfile.TemporaryDirectory();self.addCleanup(directory.cleanup)
        paths=[]
        for i,code in enumerate(codes):
            path=Path(directory.name)/f'{i}.cpp';path.write_text(code);paths.append(path)
        checker=Checker();checker.prepare(paths)
        return FastChecker(checker),paths

    def test_collision_overload_and_no_process_or_file_reads(self):
        fast,p=self.prepare(['static int x;', 'static int x;', 'void f(int){}','void f(double){}'])
        with patch('subprocess.run',side_effect=AssertionError('process')), patch('pathlib.Path.read_text',side_effect=AssertionError('read')), patch('pathlib.Path.resolve',side_effect=AssertionError('resolve')):
            self.assertEqual(fast.check(p[:2]).status,'fail')
            self.assertEqual(fast.check(p[2:]).status,'pass')
            self.assertEqual(fast.check_status(p[:2]),'fail')
            self.assertEqual(fast.check_status(p[2:]),'pass')
            self.assertEqual(fast.check_brief(p[:2]).status,'fail')
            count=fast.pair_evaluations;fast.check(p[:2]);self.assertEqual(fast.pair_evaluations,count)

    def test_anonymous_lookup_requires_unqualified_reference(self):
        fast,p=self.prepare(['namespace {int value;}','int value; int f(){return value;}','int value; int f(){return ::value;}'])
        self.assertEqual(fast.check(p[:2]).status,'fail')
        self.assertEqual(fast.check([p[0],p[2]]).status,'pass')

    def test_risk_does_not_mean_unknown(self):
        fast,p=self.prepare(['#define VALUE void\nint apple;', 'int VALUE;'])
        result=fast.check(p)
        self.assertEqual(result.status,'pass') # intentionally approximate; actual compile fails
        self.assertGreater(result.risks,0)
        fast.record_failure(p,'actual compiler rejected group')
        self.assertEqual(fast.check(p).status,'fail')
        self.assertEqual(fast.check(list(reversed(p))).status,'pass')

    def test_delta_matches_recompute_including_order(self):
        fast,p=self.prepare(['extern int x;','static int x;','int y;','#define x renamed\nint z;'])
        left=fast.group_score(p[:2]);right=fast.group_score(p[2:])
        for item in p[:2]:
            for pos in range(3):
                a,b=fast.move(left,right,item,pos)
                self.assertEqual(a,fast.group_score([Path(x) for x in a.paths]))
                self.assertEqual(b,fast.group_score([Path(x) for x in b.paths]))

    def test_distinct_and_prepared_sources_required(self):
        fast,p=self.prepare(['int x;'])
        with self.assertRaises(ValueError):fast.check([p[0],p[0]])
        with self.assertRaises(ValueError):fast.check([Path('missing.cpp')])
