package com.yqing.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.yqing.entity.SysUser;
import org.apache.ibatis.annotations.Mapper;

@Mapper
public interface UserMapper extends BaseMapper<SysUser> {
}
