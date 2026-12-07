package com.yqing.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.yqing.entity.RiskTicket;
import org.apache.ibatis.annotations.Mapper;

@Mapper
public interface TicketMapper extends BaseMapper<RiskTicket> {
}
