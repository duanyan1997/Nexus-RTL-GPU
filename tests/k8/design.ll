; ModuleID = 'LLVMDialectModule'
source_filename = "LLVMDialectModule"

@vsim.memory_layout = internal global { i8, i8, i8, i8, i8, i8, i8, i8 } zeroinitializer

define void @vsim_ciface_multi_state_k8_vsim_eval(ptr %0, ptr %1, ptr %2, ptr %3, ptr %4, ptr %5, ptr %6, ptr %7, ptr %8, ptr %9, ptr %10, ptr %11, ptr %12, ptr %13, ptr %14, ptr %15, ptr %16, ptr %17, ptr %18, ptr %19, ptr %20, ptr %21, ptr %22, ptr %23, ptr %24) {
  %26 = load i8, ptr %0, align 1
  %27 = trunc i8 %26 to i1
  %28 = load i8, ptr %1, align 1
  %29 = load i8, ptr %2, align 1
  %30 = trunc i8 %29 to i1
  %31 = load i8, ptr %3, align 1
  %32 = load i8, ptr %4, align 1
  %33 = trunc i8 %32 to i1
  %34 = load i8, ptr %5, align 1
  %35 = load i8, ptr %6, align 1
  %36 = trunc i8 %35 to i1
  %37 = load i8, ptr %7, align 1
  %38 = load i8, ptr %8, align 1
  %39 = trunc i8 %38 to i1
  %40 = load i8, ptr %9, align 1
  %41 = load i8, ptr %10, align 1
  %42 = trunc i8 %41 to i1
  %43 = load i8, ptr %11, align 1
  %44 = load i8, ptr %12, align 1
  %45 = trunc i8 %44 to i1
  %46 = load i8, ptr %13, align 1
  %47 = load i8, ptr %14, align 1
  %48 = trunc i8 %47 to i1
  %49 = load i8, ptr %15, align 1
  %50 = load i8, ptr %16, align 1
  %51 = trunc i8 %50 to i1
  %52 = call { i8, i8, i8, i8, i8, i8, i8, i8 } @multi_state_k8_vsim_eval(i1 %27, i8 %28, i1 %30, i8 %31, i1 %33, i8 %34, i1 %36, i8 %37, i1 %39, i8 %40, i1 %42, i8 %43, i1 %45, i8 %46, i1 %48, i8 %49, i1 %51)
  %53 = extractvalue { i8, i8, i8, i8, i8, i8, i8, i8 } %52, 0
  %54 = extractvalue { i8, i8, i8, i8, i8, i8, i8, i8 } %52, 1
  %55 = extractvalue { i8, i8, i8, i8, i8, i8, i8, i8 } %52, 2
  %56 = extractvalue { i8, i8, i8, i8, i8, i8, i8, i8 } %52, 3
  %57 = extractvalue { i8, i8, i8, i8, i8, i8, i8, i8 } %52, 4
  %58 = extractvalue { i8, i8, i8, i8, i8, i8, i8, i8 } %52, 5
  %59 = extractvalue { i8, i8, i8, i8, i8, i8, i8, i8 } %52, 6
  %60 = extractvalue { i8, i8, i8, i8, i8, i8, i8, i8 } %52, 7
  store i8 %53, ptr %17, align 1
  store i8 %54, ptr %18, align 1
  store i8 %55, ptr %19, align 1
  store i8 %56, ptr %20, align 1
  store i8 %57, ptr %21, align 1
  store i8 %58, ptr %22, align 1
  store i8 %59, ptr %23, align 1
  store i8 %60, ptr %24, align 1
  ret void
}

define { i8, i8, i8, i8, i8, i8, i8, i8 } @multi_state_k8_vsim_eval(i1 %0, i8 %1, i1 %2, i8 %3, i1 %4, i8 %5, i1 %6, i8 %7, i1 %8, i8 %9, i1 %10, i8 %11, i1 %12, i8 %13, i1 %14, i8 %15, i1 %16) {
  %18 = xor i1 %0, true
  %19 = load i8, ptr @vsim.memory_layout, align 1
  %20 = add i8 %19, %1
  %21 = select i1 %18, i8 %19, i8 %20
  %22 = select i1 %16, i8 0, i8 %21
  %23 = xor i1 %2, true
  %24 = load i8, ptr getelementptr inbounds ({ i8, i8, i8, i8, i8, i8, i8, i8 }, ptr @vsim.memory_layout, i32 0, i32 1), align 1
  %25 = add i8 %24, %3
  %26 = select i1 %23, i8 %24, i8 %25
  %27 = select i1 %16, i8 0, i8 %26
  %28 = xor i1 %4, true
  %29 = load i8, ptr getelementptr inbounds ({ i8, i8, i8, i8, i8, i8, i8, i8 }, ptr @vsim.memory_layout, i32 0, i32 2), align 1
  %30 = add i8 %29, %5
  %31 = select i1 %28, i8 %29, i8 %30
  %32 = select i1 %16, i8 0, i8 %31
  %33 = xor i1 %6, true
  %34 = load i8, ptr getelementptr inbounds ({ i8, i8, i8, i8, i8, i8, i8, i8 }, ptr @vsim.memory_layout, i32 0, i32 3), align 1
  %35 = add i8 %34, %7
  %36 = select i1 %33, i8 %34, i8 %35
  %37 = select i1 %16, i8 0, i8 %36
  %38 = xor i1 %8, true
  %39 = load i8, ptr getelementptr inbounds ({ i8, i8, i8, i8, i8, i8, i8, i8 }, ptr @vsim.memory_layout, i32 0, i32 4), align 1
  %40 = add i8 %39, %9
  %41 = select i1 %38, i8 %39, i8 %40
  %42 = select i1 %16, i8 0, i8 %41
  %43 = xor i1 %10, true
  %44 = load i8, ptr getelementptr inbounds ({ i8, i8, i8, i8, i8, i8, i8, i8 }, ptr @vsim.memory_layout, i32 0, i32 5), align 1
  %45 = add i8 %44, %11
  %46 = select i1 %43, i8 %44, i8 %45
  %47 = select i1 %16, i8 0, i8 %46
  %48 = xor i1 %12, true
  %49 = load i8, ptr getelementptr inbounds ({ i8, i8, i8, i8, i8, i8, i8, i8 }, ptr @vsim.memory_layout, i32 0, i32 6), align 1
  %50 = add i8 %49, %13
  %51 = select i1 %48, i8 %49, i8 %50
  %52 = select i1 %16, i8 0, i8 %51
  %53 = xor i1 %14, true
  %54 = load i8, ptr getelementptr inbounds ({ i8, i8, i8, i8, i8, i8, i8, i8 }, ptr @vsim.memory_layout, i32 0, i32 7), align 1
  %55 = add i8 %54, %15
  %56 = select i1 %53, i8 %54, i8 %55
  %57 = select i1 %16, i8 0, i8 %56
  %58 = insertvalue { i8, i8, i8, i8, i8, i8, i8, i8 } undef, i8 %19, 0
  %59 = insertvalue { i8, i8, i8, i8, i8, i8, i8, i8 } %58, i8 %24, 1
  %60 = insertvalue { i8, i8, i8, i8, i8, i8, i8, i8 } %59, i8 %29, 2
  %61 = insertvalue { i8, i8, i8, i8, i8, i8, i8, i8 } %60, i8 %34, 3
  %62 = insertvalue { i8, i8, i8, i8, i8, i8, i8, i8 } %61, i8 %39, 4
  %63 = insertvalue { i8, i8, i8, i8, i8, i8, i8, i8 } %62, i8 %44, 5
  %64 = insertvalue { i8, i8, i8, i8, i8, i8, i8, i8 } %63, i8 %49, 6
  %65 = insertvalue { i8, i8, i8, i8, i8, i8, i8, i8 } %64, i8 %54, 7
  ret { i8, i8, i8, i8, i8, i8, i8, i8 } %65
}

define void @vsim_ciface_multi_state_k8(ptr %0, ptr %1, ptr %2, ptr %3, ptr %4, ptr %5, ptr %6, ptr %7, ptr %8, ptr %9, ptr %10, ptr %11, ptr %12, ptr %13, ptr %14, ptr %15, ptr %16, ptr %17, ptr %18, ptr %19, ptr %20, ptr %21, ptr %22, ptr %23, ptr %24) {
  %26 = load i8, ptr %0, align 1
  %27 = trunc i8 %26 to i1
  %28 = load i8, ptr %1, align 1
  %29 = load i8, ptr %2, align 1
  %30 = trunc i8 %29 to i1
  %31 = load i8, ptr %3, align 1
  %32 = load i8, ptr %4, align 1
  %33 = trunc i8 %32 to i1
  %34 = load i8, ptr %5, align 1
  %35 = load i8, ptr %6, align 1
  %36 = trunc i8 %35 to i1
  %37 = load i8, ptr %7, align 1
  %38 = load i8, ptr %8, align 1
  %39 = trunc i8 %38 to i1
  %40 = load i8, ptr %9, align 1
  %41 = load i8, ptr %10, align 1
  %42 = trunc i8 %41 to i1
  %43 = load i8, ptr %11, align 1
  %44 = load i8, ptr %12, align 1
  %45 = trunc i8 %44 to i1
  %46 = load i8, ptr %13, align 1
  %47 = load i8, ptr %14, align 1
  %48 = trunc i8 %47 to i1
  %49 = load i8, ptr %15, align 1
  %50 = load i8, ptr %16, align 1
  %51 = trunc i8 %50 to i1
  %52 = call { i8, i8, i8, i8, i8, i8, i8, i8 } @multi_state_k8(i1 %27, i8 %28, i1 %30, i8 %31, i1 %33, i8 %34, i1 %36, i8 %37, i1 %39, i8 %40, i1 %42, i8 %43, i1 %45, i8 %46, i1 %48, i8 %49, i1 %51)
  %53 = extractvalue { i8, i8, i8, i8, i8, i8, i8, i8 } %52, 0
  %54 = extractvalue { i8, i8, i8, i8, i8, i8, i8, i8 } %52, 1
  %55 = extractvalue { i8, i8, i8, i8, i8, i8, i8, i8 } %52, 2
  %56 = extractvalue { i8, i8, i8, i8, i8, i8, i8, i8 } %52, 3
  %57 = extractvalue { i8, i8, i8, i8, i8, i8, i8, i8 } %52, 4
  %58 = extractvalue { i8, i8, i8, i8, i8, i8, i8, i8 } %52, 5
  %59 = extractvalue { i8, i8, i8, i8, i8, i8, i8, i8 } %52, 6
  %60 = extractvalue { i8, i8, i8, i8, i8, i8, i8, i8 } %52, 7
  store i8 %53, ptr %17, align 1
  store i8 %54, ptr %18, align 1
  store i8 %55, ptr %19, align 1
  store i8 %56, ptr %20, align 1
  store i8 %57, ptr %21, align 1
  store i8 %58, ptr %22, align 1
  store i8 %59, ptr %23, align 1
  store i8 %60, ptr %24, align 1
  ret void
}

define { i8, i8, i8, i8, i8, i8, i8, i8 } @multi_state_k8(i1 %0, i8 %1, i1 %2, i8 %3, i1 %4, i8 %5, i1 %6, i8 %7, i1 %8, i8 %9, i1 %10, i8 %11, i1 %12, i8 %13, i1 %14, i8 %15, i1 %16) {
  %18 = xor i1 %0, true
  %19 = load i8, ptr @vsim.memory_layout, align 1
  %20 = add i8 %19, %1
  %21 = select i1 %18, i8 %19, i8 %20
  %22 = select i1 %16, i8 0, i8 %21
  store i8 %22, ptr @vsim.memory_layout, align 1
  %23 = xor i1 %2, true
  %24 = load i8, ptr getelementptr inbounds ({ i8, i8, i8, i8, i8, i8, i8, i8 }, ptr @vsim.memory_layout, i32 0, i32 1), align 1
  %25 = add i8 %24, %3
  %26 = select i1 %23, i8 %24, i8 %25
  %27 = select i1 %16, i8 0, i8 %26
  store i8 %27, ptr getelementptr inbounds ({ i8, i8, i8, i8, i8, i8, i8, i8 }, ptr @vsim.memory_layout, i32 0, i32 1), align 1
  %28 = xor i1 %4, true
  %29 = load i8, ptr getelementptr inbounds ({ i8, i8, i8, i8, i8, i8, i8, i8 }, ptr @vsim.memory_layout, i32 0, i32 2), align 1
  %30 = add i8 %29, %5
  %31 = select i1 %28, i8 %29, i8 %30
  %32 = select i1 %16, i8 0, i8 %31
  store i8 %32, ptr getelementptr inbounds ({ i8, i8, i8, i8, i8, i8, i8, i8 }, ptr @vsim.memory_layout, i32 0, i32 2), align 1
  %33 = xor i1 %6, true
  %34 = load i8, ptr getelementptr inbounds ({ i8, i8, i8, i8, i8, i8, i8, i8 }, ptr @vsim.memory_layout, i32 0, i32 3), align 1
  %35 = add i8 %34, %7
  %36 = select i1 %33, i8 %34, i8 %35
  %37 = select i1 %16, i8 0, i8 %36
  store i8 %37, ptr getelementptr inbounds ({ i8, i8, i8, i8, i8, i8, i8, i8 }, ptr @vsim.memory_layout, i32 0, i32 3), align 1
  %38 = xor i1 %8, true
  %39 = load i8, ptr getelementptr inbounds ({ i8, i8, i8, i8, i8, i8, i8, i8 }, ptr @vsim.memory_layout, i32 0, i32 4), align 1
  %40 = add i8 %39, %9
  %41 = select i1 %38, i8 %39, i8 %40
  %42 = select i1 %16, i8 0, i8 %41
  store i8 %42, ptr getelementptr inbounds ({ i8, i8, i8, i8, i8, i8, i8, i8 }, ptr @vsim.memory_layout, i32 0, i32 4), align 1
  %43 = xor i1 %10, true
  %44 = load i8, ptr getelementptr inbounds ({ i8, i8, i8, i8, i8, i8, i8, i8 }, ptr @vsim.memory_layout, i32 0, i32 5), align 1
  %45 = add i8 %44, %11
  %46 = select i1 %43, i8 %44, i8 %45
  %47 = select i1 %16, i8 0, i8 %46
  store i8 %47, ptr getelementptr inbounds ({ i8, i8, i8, i8, i8, i8, i8, i8 }, ptr @vsim.memory_layout, i32 0, i32 5), align 1
  %48 = xor i1 %12, true
  %49 = load i8, ptr getelementptr inbounds ({ i8, i8, i8, i8, i8, i8, i8, i8 }, ptr @vsim.memory_layout, i32 0, i32 6), align 1
  %50 = add i8 %49, %13
  %51 = select i1 %48, i8 %49, i8 %50
  %52 = select i1 %16, i8 0, i8 %51
  store i8 %52, ptr getelementptr inbounds ({ i8, i8, i8, i8, i8, i8, i8, i8 }, ptr @vsim.memory_layout, i32 0, i32 6), align 1
  %53 = xor i1 %14, true
  %54 = load i8, ptr getelementptr inbounds ({ i8, i8, i8, i8, i8, i8, i8, i8 }, ptr @vsim.memory_layout, i32 0, i32 7), align 1
  %55 = add i8 %54, %15
  %56 = select i1 %53, i8 %54, i8 %55
  %57 = select i1 %16, i8 0, i8 %56
  store i8 %57, ptr getelementptr inbounds ({ i8, i8, i8, i8, i8, i8, i8, i8 }, ptr @vsim.memory_layout, i32 0, i32 7), align 1
  %58 = insertvalue { i8, i8, i8, i8, i8, i8, i8, i8 } undef, i8 %19, 0
  %59 = insertvalue { i8, i8, i8, i8, i8, i8, i8, i8 } %58, i8 %24, 1
  %60 = insertvalue { i8, i8, i8, i8, i8, i8, i8, i8 } %59, i8 %29, 2
  %61 = insertvalue { i8, i8, i8, i8, i8, i8, i8, i8 } %60, i8 %34, 3
  %62 = insertvalue { i8, i8, i8, i8, i8, i8, i8, i8 } %61, i8 %39, 4
  %63 = insertvalue { i8, i8, i8, i8, i8, i8, i8, i8 } %62, i8 %44, 5
  %64 = insertvalue { i8, i8, i8, i8, i8, i8, i8, i8 } %63, i8 %49, 6
  %65 = insertvalue { i8, i8, i8, i8, i8, i8, i8, i8 } %64, i8 %54, 7
  ret { i8, i8, i8, i8, i8, i8, i8, i8 } %65
}

!llvm.module.flags = !{!0}

!0 = !{i32 2, !"Debug Info Version", i32 3}
